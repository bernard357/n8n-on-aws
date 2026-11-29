"""The ``<name>-n8n`` stack on EKS: cluster, add-ons, the n8n Helm release, ingress.

The stack replaces the ECS service stack. Its design decisions are in issue 11:

* the official n8n chart renders the Kubernetes objects, with values generated from
  the plan (see :mod:`helm_values`);
* secrets go from Secrets Manager to Kubernetes through External Secrets, and pods
  reach AWS through EKS Pod Identity;
* the load balancer is created by the AWS Load Balancer Controller from the Ingress,
  so its host name is only known after deployment: the domain points at it by hand.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, cast

import aws_cdk as cdk
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_eks as eks_l1
from aws_cdk import aws_eks_v2 as eks
from aws_cdk import aws_iam as iam
from aws_cdk import aws_kms as kms
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as route53_targets
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_wafv2 as wafv2
from aws_cdk import custom_resources as cr
from aws_cdk.lambda_layer_kubectl_v35 import KubectlV35Layer
from constructs import Construct

from ..config.models import Deployment, SecretRef
from ..plan import Plan
from .alb_lookup import LOOKUP_ID, AlbLookup
from .data import DataStack
from .data import _selection_kwargs as selection
from .edge import EdgeStack, hosted_zone, needs_edge_auth
from .front import EdgeFront
from .helm_values import (
    OIDC_SECRET_NAME,
    RELEASE,
    SECRET_NAME,
    SERVICE_ACCOUNT,
    behind_cloudfront,
    chart_values,
    core_literals,
    internet_facing,
    load_balancer_name,
    secret_data,
)
from .network import NetworkStack
from .shared import build_budget, build_cognito
from .waf import web_acl

if TYPE_CHECKING:
    from .dashboard import DashboardBuilder

ESO_REPOSITORY = "https://charts.external-secrets.io"
ESO_VERSION = "2.15.0"
ESO_NAMESPACE = "external-secrets"
ESO_SERVICE_ACCOUNT = "external-secrets"
KEDA_REPOSITORY = "https://kedacore.github.io/charts"
KEDA_VERSION = "2.21.1"
KEDA_NAMESPACE = "keda"
INGRESS_CLASS = "alb"
AUTO_MODE_CONTROLLER = "eks.amazonaws.com/alb"
GRAVITON = re.compile(r"^[a-z]+\d+[a-z]*g[a-z]*\.")
DATABASE_SECRET = "${database.secret}"


class EksStack(EdgeFront):
    """n8n on Kubernetes: one Helm release, on a new or an existing cluster."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        d: Deployment,
        plan: Plan,
        network: NetworkStack,
        data: DataStack,
        edge: EdgeStack | None,
        **kwargs: Any,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.d = d
        self.plan = plan
        self.network = network
        self.data = data
        self.edge = edge
        self.eks = d.runtime.eks
        self.namespace = self.eks.namespace
        self.operations: DashboardBuilder | None = None
        self.zone = hosted_zone(self, d) if d.ingress.domain else None
        self.url = self._resolve(plan.url)
        self.prerequisites: list[Construct] = []
        self.nodes: list[eks.Nodegroup] = []
        self.node_role: iam.IRole | None = None
        self.cluster: eks.ICluster
        self.created: eks.Cluster | None
        self.ingress_class: eks.KubernetesManifest | None
        self.insights = False
        self.distribution: cloudfront.Distribution | None = None
        self.edge_acl: wafv2.CfnWebACL | None = None
        self.auth_function: lambda_.Function | None = None
        self.alb_acl: wafv2.CfnWebACL | None = None
        self.alb = None  # the ALB is the controller's: see load_balancer
        self._cluster()
        self._data_access()
        self._identity()
        self._add_ons()
        self._release()
        self.load_balancer = AlbLookup(
            self,
            LOOKUP_ID,
            name=load_balancer_name(d),
            revision="internet-facing" if internet_facing(d) else "internal",
        )
        self.load_balancer.node.add_dependency(self.release)
        if behind_cloudfront(d):
            self._distribution(self._origin())
        if needs_edge_auth(d):
            self._edge_auth_config()
        self._dns()
        build_budget(self, d)
        self._outputs()

    # --------------------------------------------------------------- tokens
    def _placeholders(self) -> dict[str, str]:
        values: dict[str, str] = {"${aws.region}": self.region}
        data = self.data
        if data.db_endpoint:
            values["${database.endpoint}"] = data.db_endpoint
        if data.queue_endpoint:
            values["${queue.endpoint}"] = data.queue_endpoint
        if data.bucket is not None:
            values["${storage.bucket}"] = data.bucket.bucket_name
        return values

    def _resolve(self, value: str) -> str:
        for placeholder, token in self._placeholders().items():
            value = value.replace(placeholder, token)
        return value

    @property
    def auto_mode(self) -> bool:
        spec = self.eks.cluster
        return spec.kind == "create" and spec.compute == "auto"

    # -------------------------------------------------------------- cluster
    def _kubectl(self, role: iam.IRole | None = None) -> eks.KubectlProviderOptions:
        return eks.KubectlProviderOptions(
            kubectl_layer=KubectlV35Layer(self, "Kubectl"), role=role
        )

    def _cluster(self) -> None:
        spec = self.eks.cluster
        net = self.network
        admin = eks.AccessPolicy.from_access_policy_name(
            "AmazonEKSClusterAdminPolicy",
            access_scope_type=eks.AccessScopeType.CLUSTER,
        )
        if spec.kind == "create":
            common: dict[str, Any] = {
                "cluster_name": self.d.name,
                "version": eks.KubernetesVersion.of(spec.version),
                "vpc": net.vpc,
                "vpc_subnets": [net.task_subnets],
                "endpoint_access": eks.EndpointAccess.PUBLIC_AND_PRIVATE,
                "kubectl_provider_options": self._kubectl(),
                "removal_policy": cdk.RemovalPolicy.DESTROY,
            }
            if spec.compute == "auto":
                self.node_role = iam.Role(
                    self,
                    "NodeRole",
                    assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
                    managed_policies=[
                        iam.ManagedPolicy.from_aws_managed_policy_name(name)
                        for name in (
                            "AmazonEKSWorkerNodeMinimalPolicy",
                            "AmazonEC2ContainerRegistryPullOnly",
                        )
                    ],
                )
                cluster = eks.Cluster(
                    self,
                    "Cluster",
                    default_capacity_type=eks.DefaultCapacityType.AUTOMODE,
                    compute=eks.ComputeConfig(
                        node_pools=["system", "general-purpose"],
                        node_role=self.node_role,
                    ),
                    **common,
                )
            else:
                cluster = eks.Cluster(
                    self,
                    "Cluster",
                    default_capacity_type=eks.DefaultCapacityType.NODEGROUP,
                    default_capacity=0,
                    alb_controller=eks.AlbControllerOptions(
                        version=eks.AlbControllerVersion.V3_2_2,
                        removal_policy=cdk.RemovalPolicy.DESTROY,
                    ),
                    **common,
                )
                self._node_group(cluster)
            # jsii types Cluster as lacking one ICluster member; it is one.
            self.cluster = cast(eks.ICluster, cluster)
            self.created = cluster
            for index, arn in enumerate(spec.admin_role_arns):
                cluster.grant_access(f"Admin{index}", arn, [admin])
            self.security_group_id = cluster.cluster_security_group_id
            return
        handler = iam.Role(
            self,
            "KubectlRole",
            assumed_by=iam.AccountRootPrincipal(),
            description=f"kubectl and helm access of the {self.d.name} stack",
        )
        self.security_group_id = self._cluster_security_group(spec.name)
        known = eks.Cluster.from_cluster_attributes(
            self,
            "ClusterInfo",
            cluster_name=spec.name,
            vpc=net.vpc,
            cluster_security_group_id=self.security_group_id,
        )
        provider = eks.KubectlProvider(
            self,
            "KubectlProvider",
            cluster=known,
            kubectl_layer=KubectlV35Layer(self, "Kubectl"),
            role=handler,
        )
        self.cluster = eks.Cluster.from_cluster_attributes(
            self,
            "Cluster",
            cluster_name=spec.name,
            vpc=net.vpc,
            cluster_security_group_id=self.security_group_id,
            kubectl_provider=provider,
        )
        self.created = None
        entry = eks.AccessEntry(
            self,
            "KubectlAccess",
            cluster=self.cluster,
            principal=handler.role_arn,
            access_policies=[admin],
        )
        self.prerequisites.append(entry)
        for index, arn in enumerate(spec.admin_role_arns):
            self.prerequisites.append(
                eks.AccessEntry(
                    self,
                    f"Admin{index}",
                    cluster=self.cluster,
                    principal=arn,
                    access_policies=[admin],
                )
            )

    def _node_group(self, cluster: eks.Cluster) -> None:
        spec = self.eks.cluster
        assert spec.kind == "create"
        group = spec.node_group
        types = group.instance_types
        arm = GRAVITON.match(types[0]) is not None
        group_nodes = cluster.add_nodegroup_capacity(
            "Nodes",
            instance_types=[ec2.InstanceType(t) for t in types],
            min_size=group.min,
            desired_size=group.min,
            max_size=group.max,
            subnets=self.network.task_subnets,
            ami_type=eks.NodegroupAmiType.AL2023_ARM_64_STANDARD
            if arm
            else eks.NodegroupAmiType.AL2023_X86_64_STANDARD,
        )
        self.nodes.append(group_nodes)
        self.node_role = group_nodes.role
        # Pod Identity needs its agent on nodes we manage; Auto Mode ships it.
        agent = eks_l1.CfnAddon(
            self,
            "PodIdentityAgent",
            addon_name="eks-pod-identity-agent",
            cluster_name=cluster.cluster_name,
        )
        agent.node.add_dependency(self.nodes[0])
        self.prerequisites.append(agent)

    def _cluster_security_group(self, name: str) -> str:
        """The security group that pods of an existing cluster use."""
        log_group = logs.LogGroup(
            self,
            "ClusterLookupLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )
        lookup = cr.AwsCustomResource(
            self,
            "ClusterLookup",
            on_update=cr.AwsSdkCall(
                service="EKS",
                action="describeCluster",
                parameters={"name": name},
                physical_resource_id=cr.PhysicalResourceId.of(f"cluster-{name}"),
                output_paths=["cluster.resourcesVpcConfig.clusterSecurityGroupId"],
            ),
            policy=cr.AwsCustomResourcePolicy.from_sdk_calls(
                resources=cr.AwsCustomResourcePolicy.ANY_RESOURCE
            ),
            install_latest_aws_sdk=False,
            log_group=log_group,
        )
        lookup.node.add_dependency(log_group)
        return lookup.get_response_field(
            "cluster.resourcesVpcConfig.clusterSecurityGroupId"
        )

    # ----------------------------------------------------------------- data
    def _data_access(self) -> None:
        """Let the pods reach the database and the queue: they share the cluster
        security group, which the data security group must admit."""
        d = self.d
        net = self.network
        sg = self.security_group_id
        targets: list[tuple[str, int, str]] = []
        if d.database.kind in ("aurora-serverless", "aurora", "rds"):
            targets.append((net.sg_data.security_group_id, 5432, "database"))
        if d.is_queued and d.queue.kind in ("elasticache-serverless", "elasticache"):
            targets.append((net.sg_data.security_group_id, 6379, "queue"))
        if d.database.kind == "external" and d.database.security_group_id:
            targets.append((d.database.security_group_id, d.database.port, "database"))
        if d.is_queued and d.queue.kind == "external" and d.queue.security_group_id:
            targets.append((d.queue.security_group_id, d.queue.port, "queue"))
        for index, (group, port, label) in enumerate(targets):
            rule = ec2.CfnSecurityGroupIngress(
                self,
                f"Access{index}",
                group_id=group,
                ip_protocol="tcp",
                from_port=port,
                to_port=port,
                source_security_group_id=sg,
                description=f"n8n {d.name} pods to {label}",
            )
            self.prerequisites.append(rule)

    # ------------------------------------------------------------- identity
    def _pod_role(self, construct_id: str) -> iam.Role:
        return iam.Role(
            self,
            construct_id,
            assumed_by=iam.SessionTagsPrincipal(
                iam.ServicePrincipal("pods.eks.amazonaws.com")
            ),
        )

    def _associate(
        self, construct_id: str, namespace: str, account: str, role: iam.Role
    ) -> eks_l1.CfnPodIdentityAssociation:
        association = eks_l1.CfnPodIdentityAssociation(
            self,
            construct_id,
            cluster_name=self.cluster.cluster_name,
            namespace=namespace,
            service_account=account,
            role_arn=role.role_arn,
        )
        for dependency in self.prerequisites:
            association.node.add_dependency(dependency)
        return association

    def _secret_resources(self) -> list[str]:
        resources: list[str] = []
        for ref in secret_data(self.plan).values():
            key = self._remote_key(ref)
            if key.startswith("arn:") or key.startswith("${Token"):
                resources.append(key)
            elif key.startswith("$"):
                resources.append(key)
            else:
                resources.append(
                    self.format_arn(
                        service="secretsmanager",
                        resource="secret",
                        resource_name=f"{key}-??????",
                        arn_format=cdk.ArnFormat.COLON_RESOURCE_NAME,
                    )
                )
        oidc = self.d.auth.oidc
        if self.d.auth.mode == "alb-oidc" and oidc is not None:
            resources.append(self._remote_key(oidc.client_secret, name_only=True))
        return sorted(set(resources))

    def _remote_key(self, ref: SecretRef, name_only: bool = False) -> str:
        if ref.secret == DATABASE_SECRET and self.data.db_secret is not None:
            return self.data.db_secret.secret_arn
        key = ref.secret
        if name_only and not key.startswith("arn:"):
            return self.format_arn(
                service="secretsmanager",
                resource="secret",
                resource_name=f"{key}-??????",
                arn_format=cdk.ArnFormat.COLON_RESOURCE_NAME,
            )
        return key

    def _identity(self) -> None:
        """Pod Identity for n8n (S3), and for External Secrets (Secrets Manager)."""
        statements = []
        data = self.data
        role = self._pod_role("N8nRole")
        if data.bucket is not None:
            key = (
                kms.Key.from_key_arn(self, "DataKey", data.kms_key.key_arn)
                if data.kms_key is not None
                else None
            )
            bucket = s3.Bucket.from_bucket_attributes(
                self,
                "DataBucket",
                bucket_arn=data.bucket.bucket_arn,
                encryption_key=key,
            )
            bucket.grant_read_write(role)
        self.n8n_role = role
        self.n8n_association = self._associate(
            "N8nIdentity", self.namespace, SERVICE_ACCOUNT, role
        )
        self.secrets_role: iam.Role | None = None
        self.secrets_association: eks_l1.CfnPodIdentityAssociation | None = None
        if self.eks.external_secrets == "install":
            statements.append(
                iam.PolicyStatement(
                    actions=[
                        "secretsmanager:GetSecretValue",
                        "secretsmanager:DescribeSecret",
                    ],
                    resources=self._secret_resources(),
                )
            )
            statements.append(
                iam.PolicyStatement(
                    actions=["kms:Decrypt"],
                    resources=["*"],
                    conditions={
                        "StringEquals": {
                            "kms:ViaService": (
                                f"secretsmanager.{self.region}.amazonaws.com"
                            )
                        }
                    },
                )
            )
            eso = self._pod_role("SecretsRole")
            for statement in statements:
                eso.add_to_policy(statement)
            self.secrets_role = eso
            self.secrets_association = self._associate(
                "SecretsIdentity", ESO_NAMESPACE, ESO_SERVICE_ACCOUNT, eso
            )

    # -------------------------------------------------------------- add-ons
    def _add_ons(self) -> None:
        spec = self.eks
        cluster = self.cluster
        self.namespace_manifest = cluster.add_manifest(
            "Namespace",
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {"name": self.namespace},
            },
        )
        self.namespace_manifest.node.add_dependency(*self.prerequisites)
        self.external_secrets: Construct | None = None
        if spec.external_secrets == "install":
            chart = cluster.add_helm_chart(
                "ExternalSecrets",
                chart="external-secrets",
                repository=ESO_REPOSITORY,
                version=ESO_VERSION,
                release="external-secrets",
                namespace=ESO_NAMESPACE,
                create_namespace=True,
                values={"installCRDs": True},
                wait=True,
                timeout=cdk.Duration.minutes(10),
            )
            chart.node.add_dependency(*self.prerequisites)
            self.external_secrets = chart
        self.keda: Construct | None = None
        if self.d.is_queued and spec.keda == "install":
            keda = cluster.add_helm_chart(
                "Keda",
                chart="keda",
                repository=KEDA_REPOSITORY,
                version=KEDA_VERSION,
                release="keda",
                namespace=KEDA_NAMESPACE,
                create_namespace=True,
                wait=True,
                timeout=cdk.Duration.minutes(10),
            )
            keda.node.add_dependency(*self.prerequisites)
            self.keda = keda
        # Deleted before KEDA and External Secrets, whose finalizers the namespace
        # waits for: the first rollback hung on a ScaledObject whose operator was gone.
        for add_on in (self.external_secrets, self.keda):
            if add_on is not None:
                self.namespace_manifest.node.add_dependency(add_on)
        if self.auto_mode:
            self.ingress_class = cluster.add_manifest(
                "IngressClass",
                {
                    "apiVersion": "eks.amazonaws.com/v1",
                    "kind": "IngressClassParams",
                    "metadata": {"name": INGRESS_CLASS},
                    "spec": {
                        "scheme": "internet-facing"
                        if internet_facing(self.d)
                        else "internal",
                        "loadBalancerName": load_balancer_name(self.d),
                        # Auto Mode ignores the group.name annotation: without this,
                        # each Ingress of the release gets an ALB of its own.
                        "group": {"name": RELEASE},
                    },
                },
                {
                    "apiVersion": "networking.k8s.io/v1",
                    "kind": "IngressClass",
                    "metadata": {"name": INGRESS_CLASS},
                    "spec": {
                        "controller": AUTO_MODE_CONTROLLER,
                        "parameters": {
                            "apiGroup": "eks.amazonaws.com",
                            "kind": "IngressClassParams",
                            "name": INGRESS_CLASS,
                        },
                    },
                },
            )
        else:
            self.ingress_class = None
        self._insights()

    def _insights(self) -> None:
        """Container Insights for pods and nodes, on clusters we create."""
        d = self.d
        if not d.observability.container_insights or self.node_role is None:
            return
        self.node_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name(
                "CloudWatchAgentServerPolicy"
            )
        )
        addon = eks_l1.CfnAddon(
            self,
            "ContainerInsights",
            addon_name="amazon-cloudwatch-observability",
            cluster_name=self.cluster.cluster_name,
        )
        for node in self.nodes:
            addon.node.add_dependency(node)
        self.insights = True

    # -------------------------------------------------------------- release
    def _certificate_arn(self) -> str | None:
        """The ALB certificate; behind CloudFront, the ALB speaks plain HTTP."""
        ingress = self.d.ingress
        spec = ingress.certificate
        if ingress.domain is None or behind_cloudfront(self.d):
            return None
        if spec.kind == "existing":
            return spec.arn
        if spec.kind == "create":
            return acm.Certificate(
                self,
                "Certificate",
                domain_name=ingress.domain,
                validation=acm.CertificateValidation.from_dns(self.zone),
            ).certificate_arn
        return None

    def _secrets_manifests(self) -> list[dict[str, Any]]:
        """Secrets Manager to Kubernetes, through External Secrets."""
        d = self.d
        namespace = self.namespace
        manifests: list[dict[str, Any]] = [
            {
                "apiVersion": "external-secrets.io/v1",
                "kind": "SecretStore",
                "metadata": {"name": "aws-secrets-manager", "namespace": namespace},
                "spec": {
                    "provider": {
                        "aws": {"service": "SecretsManager", "region": self.region}
                    }
                },
            }
        ]
        data = []
        for name, ref in sorted(secret_data(self.plan).items()):
            remote: dict[str, str] = {"key": self._remote_key(ref)}
            if ref.key:
                remote["property"] = ref.key
            data.append({"secretKey": name, "remoteRef": remote})
        store = {"name": "aws-secrets-manager", "kind": "SecretStore"}
        manifests.append(
            {
                "apiVersion": "external-secrets.io/v1",
                "kind": "ExternalSecret",
                "metadata": {"name": SECRET_NAME, "namespace": namespace},
                "spec": {
                    "refreshInterval": "1h",
                    "secretStoreRef": store,
                    "target": {
                        "name": SECRET_NAME,
                        # The chart reads its host, port and protocol from this
                        # secret too, so they are added to the synchronized keys.
                        "template": {
                            "engineVersion": "v2",
                            "mergePolicy": "Merge",
                            "data": core_literals(self.plan),
                        },
                    },
                    "data": data,
                },
            }
        )
        oidc = d.auth.oidc
        if d.auth.mode == "alb-oidc" and oidc is not None:
            secret = oidc.client_secret
            remote = {"key": secret.secret}
            if secret.key:
                remote["property"] = secret.key
            manifests.append(
                {
                    "apiVersion": "external-secrets.io/v1",
                    "kind": "ExternalSecret",
                    "metadata": {"name": OIDC_SECRET_NAME, "namespace": namespace},
                    "spec": {
                        "refreshInterval": "1h",
                        "secretStoreRef": store,
                        "target": {
                            "name": OIDC_SECRET_NAME,
                            "template": {
                                "data": {
                                    "clientID": oidc.client_id,
                                    "clientSecret": "{{ .clientSecret }}",
                                }
                            },
                        },
                        "data": [{"secretKey": "clientSecret", "remoteRef": remote}],
                    },
                }
            )
        return manifests

    def _release(self) -> None:
        d = self.d
        cluster = self.cluster
        net = self.network
        cognito_ids: dict[str, str] | None = None
        if d.auth.mode == "alb-cognito":
            pool, client, domain = build_cognito(self, d)
            cognito_ids = {
                "arn": pool.user_pool_arn,
                "client": client.user_pool_client_id,
                "domain": domain.domain_name,
            }
        placement = net.ingress_subnets if internet_facing(d) else net.task_subnets
        subnets = cdk.Fn.join(
            ",", net.vpc.select_subnets(**selection(placement)).subnet_ids
        )
        values = chart_values(
            d,
            self.plan,
            self._resolve,
            ingress_class=INGRESS_CLASS,
            certificate_arn=self._certificate_arn(),
            cognito=cognito_ids,
            subnets=subnets,
            prefix_list=net.cloudfront_prefix_list() if behind_cloudfront(d) else None,
            waf_arn=self._alb_waf(),
        )
        manifests = cluster.add_manifest("Secrets", *self._secrets_manifests())
        manifests.node.add_dependency(self.namespace_manifest)
        if self.external_secrets is not None:
            manifests.node.add_dependency(self.external_secrets)
        spec = self.eks.chart
        # The kubectl handler takes an OCI repository as the whole chart reference
        # and ignores the chart name; a deployment found this out (403 on the parent).
        release = cluster.add_helm_chart(
            "N8n",
            chart="n8n",
            repository=spec.repository,
            version=spec.version,
            release=RELEASE,
            namespace=self.namespace,
            values=values,
            # Uninstalling waits for the controller to delete the load balancer.
            wait=True,
            timeout=cdk.Duration.minutes(15),
        )
        release.node.add_dependency(manifests)
        release.node.add_dependency(self.n8n_association)
        release.node.add_dependency(*self.prerequisites)
        for dependency in (self.keda, self.ingress_class):
            if dependency is not None:
                release.node.add_dependency(dependency)
        if self.created is not None and self.created.alb_controller is not None:
            release.node.add_dependency(self.created.alb_controller)
        for node in self.nodes:
            release.node.add_dependency(node)
        self.release = release

    # -------------------------------------------------------- ingress, dns
    def _alb_waf(self) -> str | None:
        """The regional web ACL of the ALB, set on it by the controller."""
        waf = self.d.ingress.waf
        if waf.kind == "none":
            return None
        if waf.kind == "existing":
            return waf.arn
        self.alb_acl = web_acl(self, self.d, "REGIONAL")
        return self.alb_acl.attr_arn

    def _origin(self) -> cloudfront.IOrigin:
        """The internal ALB, through a CloudFront VPC origin."""
        name = f"{self.d.name}-n8n"
        # The L2 endpoint wants an ALB object; the controller's ALB is only an ARN.
        created = cloudfront.CfnVpcOrigin(
            self,
            "VpcOrigin",
            vpc_origin_endpoint_config=cloudfront.CfnVpcOrigin.VpcOriginEndpointConfigProperty(
                arn=self.load_balancer.arn,
                name=name,
                http_port=80,
                https_port=443,
                origin_protocol_policy="http-only",
            ),
        )
        endpoint = cloudfront.VpcOrigin.from_vpc_origin_attributes(
            self,
            "VpcOriginRef",
            vpc_origin_id=created.attr_id,
            vpc_origin_arn=created.attr_arn,
            domain_name=self.load_balancer.dns_name,
        )
        return origins.VpcOrigin.with_vpc_origin(
            endpoint,
            domain_name=self.load_balancer.dns_name,
            read_timeout=cdk.Duration.seconds(60),
        )

    def _dns(self) -> None:
        """The domain points at CloudFront, or at the ALB once it exists."""
        domain = self.d.ingress.domain
        if not domain or self.zone is None:
            return
        if self.distribution is not None:
            target = route53.RecordTarget.from_alias(
                route53_targets.CloudFrontTarget(self.distribution)
            )
            route53.ARecord(
                self, "Alias", zone=self.zone, record_name=domain, target=target
            )
            route53.AaaaRecord(
                self, "AliasV6", zone=self.zone, record_name=domain, target=target
            )
            return
        route53.CfnRecordSet(
            self,
            "Alias",
            hosted_zone_id=self.zone.hosted_zone_id,
            name=domain,
            type="A",
            alias_target=route53.CfnRecordSet.AliasTargetProperty(
                dns_name=f"dualstack.{self.load_balancer.dns_name}",
                hosted_zone_id=self.load_balancer.zone_id,
                evaluate_target_health=False,
            ),
        )

    # -------------------------------------------------------------- outputs
    def _outputs(self) -> None:
        name = self.cluster.cluster_name
        cdk.CfnOutput(self, "Url", value=self.url, description="n8n editor URL")
        cdk.CfnOutput(self, "ClusterName", value=name)
        cdk.CfnOutput(
            self,
            "KubeconfigCommand",
            value=f"aws eks update-kubeconfig --name {name} --region {self.region}",
        )
        cdk.CfnOutput(
            self,
            "LoadBalancerDns",
            value=self.load_balancer.dns_name,
            description="the ALB created by the controller",
        )
        if self.distribution is not None:
            cdk.CfnOutput(
                self, "DistributionId", value=self.distribution.distribution_id
            )
