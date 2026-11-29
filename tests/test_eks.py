"""n8n on EKS: Helm values from the plan, and the synthesized stack (no AWS call)."""

from __future__ import annotations

import json
import shutil
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import aws_cdk as cdk
import pytest
import yaml
from aws_cdk.assertions import Match, Template

from n8n_on_aws.cdk import build_app, synthesis_findings
from n8n_on_aws.cdk.helm_values import SECRET_NAME, chart_values, secret_keys
from n8n_on_aws.config import load, resolve
from n8n_on_aws.plan import build_plan

from .conftest import BASE, FIXTURES, codes, merge

DOMAIN = {
    "domain": "n8n.example.com",
    "hosted_zone": {"kind": "existing", "id": "Z0123456789ABC", "name": "example.com"},
    "certificate": {"kind": "create"},
}
EKS = {"runtime": {"platform": "eks"}, "ingress": {"kind": "alb", **DOMAIN}}


def _data(name: str, *overrides: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((FIXTURES / f"{name}.yaml").read_text())
    for extra in overrides:
        data = merge(data, extra)
    return data


def _app(data: dict[str, Any]) -> cdk.App:
    result = resolve(data)
    assert result.ok and result.deployment is not None, result.findings
    app, findings = build_app(result.deployment)
    assert app is not None, findings
    return app


def stack(app: cdk.App, suffix: str) -> Template:
    for child in app.node.children:
        if isinstance(child, cdk.Stack) and child.stack_name.endswith(suffix):
            return Template.from_stack(child)
    raise AssertionError(suffix)


@cache
def new_cluster() -> Template:
    return stack(_app(_data("eks-new-cluster")), "-n8n")


@cache
def existing_cluster() -> Template:
    return stack(_app(_data("eks-existing-cluster")), "-n8n")


def charts(template: Template) -> dict[str, dict[str, Any]]:
    found = template.find_resources("Custom::AWSCDK-EKS-HelmChart")
    return {res["Properties"]["Release"]: res["Properties"] for res in found.values()}


def values_of(template: Template) -> str:
    """The values of the n8n release, with tokens flattened to text."""
    return json.dumps(charts(template)["n8n"]["Values"])


def manifests(template: Template) -> str:
    found = template.find_resources("Custom::AWSCDK-EKS-KubernetesResource")
    return json.dumps([res["Properties"]["Manifest"] for res in found.values()])


# ------------------------------------------------------------ values


def values_for(name: str, *overrides: dict[str, Any]) -> dict[str, Any]:
    result = resolve(_data(name, *overrides))
    assert result.ok and result.deployment is not None, result.findings
    d = result.deployment
    return chart_values(
        d,
        build_plan(d),
        lambda value: value,
        ingress_class="alb",
        certificate_arn="arn:aws:acm:eu-west-1:111111111111:certificate/abc",
        cognito={"arn": "arn:pool", "client": "client-id", "domain": "prefix"},
    )


def test_values_size_each_role_from_the_plan() -> None:
    values = values_for("eks-existing-cluster")
    result = load(FIXTURES / "eks-existing-cluster.yaml")
    assert result.deployment is not None
    roles = {role.name: role for role in build_plan(result.deployment).roles}
    assert values["queueMode"]["enabled"] is True
    assert values["webhookProcessor"]["enabled"] is True
    for name, key in (
        ("main", "main"),
        ("worker", "worker"),
        ("webhook", "webhookProcessor"),
    ):
        role = roles[name]
        resources = values["resources"][key]
        assert resources["requests"]["memory"] == f"{role.memory}Mi"
        assert resources["limits"] == {"memory": f"{role.memory}Mi"}
        assert resources["requests"]["cpu"] == f"{role.cpu * 1000 // 1024}m"
    assert values["queueMode"]["workerConcurrency"] == 10


def test_values_pass_the_environment_of_the_plan() -> None:
    values = values_for("eks-existing-cluster")
    names = {item["name"] for item in values["config"]["extraEnv"]}
    assert {"N8N_PROXY_HOPS", "N8N_PUBLIC_API_DISABLED"} <= names
    # Given to the chart as values, so not repeated as variables.
    assert not names & {"DB_POSTGRESDB_HOST", "EXECUTIONS_MODE", "N8N_HOST"}
    assert values["database"]["host"] == "pg.platform.internal"
    assert values["redis"]["host"] == "redis.platform.internal"
    assert values["redis"]["tls"] is True


def test_values_read_secrets_from_the_synchronized_secret() -> None:
    values = values_for("eks-existing-cluster")
    assert values["secretRefs"] == {"existingSecret": "n8n-secrets"}
    assert values["database"]["passwordSecret"]["name"] == "n8n-secrets"
    assert values["redis"]["passwordSecret"]["key"] == "QUEUE_BULL_REDIS_PASSWORD"
    assert values["license"]["enabled"] is True
    user = [
        i for i in values["config"]["extraEnv"] if i["name"] == "DB_POSTGRESDB_USER"
    ]
    assert user[0]["valueFrom"]["secretKeyRef"]["name"] == "n8n-secrets"


def test_managed_database_user_is_left_to_the_chart() -> None:
    values = values_for("eks-new-cluster")
    names = {item["name"] for item in values["config"]["extraEnv"]}
    assert "DB_POSTGRESDB_USER" not in names
    assert values["database"]["user"] == "n8n"


def test_values_run_the_task_runners_beside_workers() -> None:
    runners = values_for("eks-new-cluster")["taskRunners"]
    assert runners["enabled"] is True
    assert runners["image"]["tag"] == "2.37.1"
    assert runners["authToken"]["existingSecretKey"] == "N8N_RUNNERS_AUTH_TOKEN"
    internal = values_for("eks-new-cluster", {"n8n": {"runners": {"mode": "internal"}}})
    assert internal["taskRunners"] == {"enabled": False}


def test_keda_scales_workers_on_the_waiting_list_of_n8n() -> None:
    # ElastiCache Serverless needs a hash tag in the prefix.
    keda = values_for("eks-new-cluster")["keda"]
    trigger = keda["worker"]["triggers"][0]
    assert trigger["type"] == "redis"
    assert trigger["metadata"]["listName"] == "{n8n}:jobs:wait"
    assert trigger["metadata"]["enableTLS"] == "true"
    assert trigger["metadata"]["listLength"] == "20"
    # An external Redis keeps BullMQ's own prefix, and its password goes to KEDA.
    keda = values_for("eks-existing-cluster")["keda"]
    trigger = keda["worker"]["triggers"][0]
    assert trigger["metadata"]["listName"] == "bull:jobs:wait"
    assert trigger["authenticationRef"] == {"name": "n8n-redis"}
    assert (keda["worker"]["minReplicaCount"], keda["worker"]["maxReplicaCount"]) == (
        2,
        30,
    )


def test_without_keda_workers_scale_on_cpu() -> None:
    values = values_for("eks-new-cluster", {"runtime": {"eks": {"keda": "none"}}})
    assert values["keda"] == {"enabled": False}
    assert values["hpa"]["worker"]["enabled"] is True
    assert values["hpa"]["worker"]["targetCPUUtilizationPercentage"] == 70


def test_cognito_wall_on_the_editor_and_public_paths_around_it() -> None:
    values = values_for("eks-new-cluster")
    editor = values["ingress"]["annotations"]
    assert editor["alb.ingress.kubernetes.io/auth-type"] == "cognito"
    assert json.loads(editor["alb.ingress.kubernetes.io/auth-idp-cognito"]) == {
        "userPoolARN": "arn:pool",
        "userPoolClientID": "client-id",
        "userPoolDomain": "prefix",
    }
    assert editor["alb.ingress.kubernetes.io/group.order"] == "100"
    public = next(
        o for o in values["extraObjects"] if o["metadata"]["name"] == "n8n-public"
    )
    annotations = public["metadata"]["annotations"]
    assert not any("auth-" in key for key in annotations)
    assert annotations["alb.ingress.kubernetes.io/group.order"] == "20"
    paths = {p["path"] for p in public["spec"]["rules"][0]["http"]["paths"]}
    # Queue mode without webhook processors: main serves the webhooks.
    assert {"/webhook/*", "/healthz*", "/.well-known/oauth-*"} <= paths


def test_oidc_wall_reads_the_client_from_a_synchronized_secret() -> None:
    values = values_for("eks-existing-cluster")
    editor = values["ingress"]["annotations"]
    assert editor["alb.ingress.kubernetes.io/auth-type"] == "oidc"
    idp = json.loads(editor["alb.ingress.kubernetes.io/auth-idp-oidc"])
    assert idp["secretName"] == "n8n-login"
    assert idp["issuer"] == "https://example.okta.com"
    # The chart routes the webhook paths to the webhook processors, without the wall.
    webhook = values["ingress"]["webhookProcessor"]
    assert webhook["enabled"] is True
    assert not any("auth-" in key for key in webhook["annotations"])
    public = next(
        o for o in values["extraObjects"] if o["metadata"]["name"] == "n8n-public"
    )
    paths = {p["path"] for p in public["spec"]["rules"][0]["http"]["paths"]}
    assert "/webhook/*" not in paths and "/healthz*" in paths


def test_metrics_are_hidden_from_the_internet() -> None:
    values = values_for("eks-existing-cluster")
    hide = next(
        o for o in values["extraObjects"] if o["metadata"]["name"] == "n8n-hide-metrics"
    )
    action = hide["metadata"]["annotations"][
        "alb.ingress.kubernetes.io/actions.hide-metrics"
    ]
    assert json.loads(action)["fixedResponseConfig"]["statusCode"] == "404"
    assert hide["spec"]["rules"][0]["http"]["paths"][0]["path"] == "/metrics"


def test_multi_main_is_sticky_and_leader_elected() -> None:
    values = values_for(
        "eks-existing-cluster",
        {
            "n8n": {"license": {"edition": "enterprise"}},
            "topology": {"mode": "multi-main", "main": {"replicas": 3}},
        },
    )
    assert values["multiMain"]["enabled"] is True
    assert values["multiMain"]["replicas"] == 3
    service = values["service"]["main"]["annotations"]
    assert (
        "stickiness.enabled=true"
        in service["alb.ingress.kubernetes.io/target-group-attributes"]
    )


def test_single_topology_runs_without_a_queue() -> None:
    values = values_for("eks-new-cluster", {"topology": {"mode": "single"}})
    assert values["queueMode"] == {"enabled": False}
    assert "redis" not in values and "keda" not in values


def test_rds_trust_bundle_comes_before_n8n_starts() -> None:
    values = values_for("eks-new-cluster")
    assert values["extraInitContainers"][0]["name"] == "rds-ca"
    assert values["extraVolumeMounts"][0]["mountPath"] == "/etc/ssl/rds"


def _secret_key_refs(docs: Any) -> set[str]:
    """Keys that the rendered pods read from the synchronized secret."""
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("secretKeyRef")
            if isinstance(ref, dict) and ref.get("name") == SECRET_NAME:
                found.add(ref["key"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for doc in docs:
        walk(doc)
    return found


@pytest.mark.parametrize(
    "name, overrides",
    [
        ("eks-new-cluster", []),
        ("eks-existing-cluster", []),
        (
            "eks-new-cluster",
            [
                "ingress.kind=cloudfront",
                "ingress.cloudfront.origin=alb",
                "auth.mode=cloudfront-cognito",
                "ingress.waf.kind=managed",
            ],
        ),
    ],
    ids=["new", "existing", "cloudfront"],
)
def test_values_render_with_the_official_chart(
    name: str, overrides: list[str], tmp_path: Path
) -> None:
    """``helm template`` accepts the values; skipped without helm or network."""
    if shutil.which("helm") is None:
        pytest.skip("helm is not installed")
    result = load(FIXTURES / f"{name}.yaml", overrides=overrides)
    assert result.deployment is not None
    d = result.deployment
    values = chart_values(
        d,
        build_plan(d),
        lambda v: (
            v.replace("${database.endpoint}", "db.internal")
            .replace("${queue.endpoint}", "cache.internal")
            .replace("${storage.bucket}", "bucket")
            .replace("${aws.region}", "eu-west-1")
        ),
        ingress_class="alb",
        certificate_arn="arn:aws:acm:eu-west-1:111111111111:certificate/abc",
        cognito={"arn": "arn:pool", "client": "client-id", "domain": "prefix"},
        prefix_list="pl-cloudfront",
        waf_arn="arn:aws:wafv2:eu-west-1:111111111111:regional/webacl/n8n/abc",
    )
    chart = d.runtime.eks.chart
    pull = subprocess.run(
        ["helm", "pull", chart.repository, "--version", chart.version]
        + ["--untar", "--untardir", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    if pull.returncode != 0:
        pytest.skip(f"chart is not reachable: {pull.stderr.strip()[-200:]}")
    path = tmp_path / "values.yaml"
    path.write_text(yaml.safe_dump(values))
    render = subprocess.run(
        [
            "helm",
            "template",
            "n8n",
            str(tmp_path / "n8n"),
            "-n",
            "n8n",
            "-f",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    assert render.returncode == 0, render.stderr
    kinds = {doc["kind"] for doc in yaml.safe_load_all(render.stdout) if doc}
    assert {"Deployment", "Ingress", "ScaledObject"} <= kinds
    # Every key a pod reads from the synchronized secret must be in it: a missing
    # one leaves the pod in CreateContainerConfigError, as the first deployment showed.
    wanted = _secret_key_refs(yaml.safe_load_all(render.stdout))
    assert wanted <= secret_keys(build_plan(d)), wanted - secret_keys(build_plan(d))
    for doc in yaml.safe_load_all(render.stdout):
        if doc and doc["kind"] == "Deployment":
            for container in doc["spec"]["template"]["spec"]["containers"]:
                names = [item["name"] for item in container.get("env", [])]
                repeated = {n for n in names if names.count(n) > 1}
                # Only the user of an external database is set twice, on purpose.
                assert repeated <= {"DB_POSTGRESDB_USER"}, repeated


# ------------------------------------------------------------ stacks


def test_new_cluster_uses_auto_mode_and_admits_the_admins() -> None:
    template = new_cluster()
    template.has_resource_properties(
        "AWS::EKS::Cluster",
        {
            "Name": "n8n-eks",
            "ComputeConfig": Match.object_like({"Enabled": True}),
            "AccessConfig": {"AuthenticationMode": "API"},
        },
    )
    template.resource_count_is("AWS::EKS::Nodegroup", 0)
    template.has_resource_properties(
        "AWS::EKS::AccessEntry",
        {"PrincipalArn": "arn:aws:iam::123456789012:role/Admin"},
    )
    text = manifests(template)
    assert "IngressClassParams" in text
    assert '"group":{"name":"n8n"}' in text.replace("\\", "")


def test_new_cluster_installs_the_add_ons_and_the_official_chart() -> None:
    found = charts(new_cluster())
    assert set(found) == {"external-secrets", "keda", "n8n"}
    n8n = found["n8n"]
    assert n8n["Chart"] == "n8n"
    assert n8n["Repository"] == "oci://ghcr.io/n8n-io/n8n-helm-chart/n8n"
    assert n8n["Version"] == "1.21.0"
    assert n8n["Namespace"] == "n8n" and n8n["Wait"] is True


def test_pods_reach_aws_through_pod_identity() -> None:
    template = new_cluster()
    template.resource_count_is("AWS::EKS::PodIdentityAssociation", 2)
    template.has_resource_properties(
        "AWS::EKS::PodIdentityAssociation",
        {"Namespace": "n8n", "ServiceAccount": "n8n"},
    )
    template.has_resource_properties(
        "AWS::EKS::PodIdentityAssociation",
        {"Namespace": "external-secrets", "ServiceAccount": "external-secrets"},
    )
    template.has_resource_properties(
        "AWS::IAM::Role",
        {
            "AssumeRolePolicyDocument": Match.object_like(
                {
                    "Statement": Match.array_with(
                        [
                            Match.object_like(
                                {
                                    "Action": ["sts:AssumeRole", "sts:TagSession"],
                                    "Principal": {"Service": "pods.eks.amazonaws.com"},
                                }
                            )
                        ]
                    )
                }
            )
        },
    )


def test_secrets_flow_from_secrets_manager_through_external_secrets() -> None:
    text = manifests(new_cluster())
    assert "N8N_PROTOCOL" in text and "mergePolicy" in text
    assert '"kind":"ExternalSecret"' in text.replace('\\"', '"')
    for name in (
        "N8N_ENCRYPTION_KEY",
        "DB_POSTGRESDB_PASSWORD",
        "N8N_RUNNERS_AUTH_TOKEN",
    ):
        assert name in text


def test_pods_may_reach_the_data_services() -> None:
    template = new_cluster()
    template.has_resource_properties(
        "AWS::EC2::SecurityGroupIngress", {"FromPort": 5432, "ToPort": 5432}
    )
    template.has_resource_properties(
        "AWS::EC2::SecurityGroupIngress", {"FromPort": 6379, "ToPort": 6379}
    )


def test_release_values_are_generated_from_the_plan() -> None:
    text = values_of(new_cluster())
    for fragment in ("workerReplicaCount", "taskRunners", "alb.ingress.kubernetes.io"):
        assert fragment in text


def test_existing_cluster_is_looked_up_and_not_created() -> None:
    template = existing_cluster()
    template.resource_count_is("AWS::EKS::Cluster", 0)
    template.resource_count_is("AWS::EKS::Nodegroup", 0)
    template.has_resource_properties(
        "Custom::AWS", {"Create": Match.string_like_regexp("describeCluster")}
    )
    # Only the access of our own kubectl role: we do not own the cluster's access.
    template.resource_count_is("AWS::EKS::AccessEntry", 1)


def test_existing_cluster_installs_only_what_it_lacks() -> None:
    # The sample has KEDA and the load balancer controller already.
    assert set(charts(existing_cluster())) == {"external-secrets", "n8n"}
    found = charts(
        stack(
            _app(
                _data(
                    "eks-existing-cluster",
                    {"runtime": {"eks": {"external_secrets": "existing"}}},
                )
            ),
            "-n8n",
        )
    )
    assert set(found) == {"n8n"}


def test_managed_nodes_on_graviton_with_the_load_balancer_controller() -> None:
    app = _app(
        _data(
            "eks-new-cluster",
            {
                "runtime": {
                    "eks": {"cluster": {"compute": "managed-nodes"}},
                },
                "observability": {"container_insights": True},
            },
        )
    )
    template = stack(app, "-n8n")
    template.has_resource_properties(
        "AWS::EKS::Nodegroup",
        {
            "AmiType": "AL2023_ARM_64_STANDARD",
            "InstanceTypes": ["m7g.large"],
            "ScalingConfig": {"DesiredSize": 2, "MaxSize": 6, "MinSize": 2},
        },
    )
    template.has_resource_properties(
        "AWS::EKS::Addon", {"AddonName": "eks-pod-identity-agent"}
    )
    template.has_resource_properties(
        "AWS::EKS::Addon", {"AddonName": "amazon-cloudwatch-observability"}
    )
    assert "aws-load-balancer-controller" in {
        chart["Chart"] for chart in charts(template).values()
    }
    assert "IngressClassParams" not in manifests(template)


def test_the_deployment_keeps_its_three_stacks() -> None:
    app = _app(_data("eks-new-cluster"))
    names = sorted(c.stack_name for c in app.node.children if isinstance(c, cdk.Stack))
    assert names == ["n8n-eks-data", "n8n-eks-n8n", "n8n-eks-network"]


# ------------------------------------------------------------ findings


def test_eks_samples_no_longer_stop_at_a_not_yet_finding() -> None:
    for name in ("eks-new-cluster", "eks-existing-cluster"):
        result = load(FIXTURES / f"{name}.yaml")
        assert result.deployment is not None
        assert synthesis_findings(result.deployment) == []


def test_ignored_ecs_features_are_reported_on_eks() -> None:
    result = load(
        FIXTURES / "eks-new-cluster.yaml",
        overrides=["finops.schedule.kind=office-hours"],
    )
    assert result.deployment is not None
    findings = synthesis_findings(result.deployment)
    assert [f.path for f in findings if f.code == "C2"] == ["finops.schedule"]


def test_without_keda_the_degraded_scaling_is_reported() -> None:
    result = load(
        FIXTURES / "eks-new-cluster.yaml", overrides=["runtime.eks.keda=none"]
    )
    assert result.deployment is not None
    findings = synthesis_findings(result.deployment)
    assert [f.path for f in findings if f.code == "C2"] == ["runtime.eks.keda"]


def _rule(extra: dict[str, Any]) -> set[str]:
    return codes(resolve(merge(merge(BASE, EKS), extra)))


def test_t20_fargate_is_rejected() -> None:
    assert "T20" in _rule(
        {"runtime": {"eks": {"cluster": {"kind": "create", "compute": "fargate"}}}}
    )
    assert "T20" not in _rule(
        {"runtime": {"eks": {"cluster": {"kind": "create", "compute": "auto"}}}}
    )


def test_t21_controller_install_needs_a_cluster_we_create() -> None:
    existing = {"kind": "existing", "name": "platform"}
    assert "T21" in _rule({"runtime": {"eks": {"cluster": existing}}})
    ok = {"cluster": existing, "load_balancer_controller": "existing"}
    assert "T21" not in _rule({"runtime": {"eks": ok}})


# ------------------------------------------------------- CloudFront on EKS

CLOUDFRONT = {
    "ingress": {"kind": "cloudfront", "cloudfront": {"origin": "alb"}},
    "auth": {"mode": "cloudfront-cognito"},
}


def _cloudfront_app(*extra: dict[str, Any]) -> cdk.App:
    return _app(_data("eks-new-cluster", CLOUDFRONT, *extra))


@cache
def behind_cloudfront() -> Template:
    return stack(_cloudfront_app(), "-n8n")


def test_alb_behind_cloudfront_is_internal_and_open_to_cloudfront_only() -> None:
    values = chart_values(
        *_resolved("eks-new-cluster", CLOUDFRONT),
        lambda value: value,
        ingress_class="alb",
        prefix_list="pl-cloudfront",
    )
    editor = values["ingress"]["annotations"]
    assert editor["alb.ingress.kubernetes.io/scheme"] == "internal"
    assert editor["alb.ingress.kubernetes.io/load-balancer-name"] == "n8n-eks-n8n"
    assert (
        editor["alb.ingress.kubernetes.io/security-group-prefix-lists"]
        == "pl-cloudfront"
    )
    assert "alb.ingress.kubernetes.io/inbound-cidrs" not in editor
    assert "alb.ingress.kubernetes.io/certificate-arn" not in editor
    assert editor["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTP": 80}]'
    # The wall is at the edge, so the ALB carries none.
    assert not any("auth-" in key for key in editor)


def _resolved(name: str, *overrides: dict[str, Any]) -> tuple[Any, Any]:
    result = resolve(_data(name, *overrides))
    assert result.ok and result.deployment is not None, result.findings
    return result.deployment, build_plan(result.deployment)


def test_cloudfront_reaches_the_controller_alb_through_a_vpc_origin() -> None:
    template = behind_cloudfront()
    template.has_resource_properties(
        "AWS::CloudFront::VpcOrigin",
        {
            "VpcOriginEndpointConfig": Match.object_like(
                {
                    "HTTPPort": 80,
                    "OriginProtocolPolicy": "http-only",
                    "Arn": {"Fn::GetAtt": [Match.any_value(), "Arn"]},
                }
            )
        },
    )
    template.resource_count_is("AWS::CloudFront::Distribution", 1)
    template.has_resource_properties(
        "AWS::CloudFormation::CustomResource",
        {"Name": "n8n-eks-n8n", "Revision": "internal"},
    )


def test_the_lookup_waits_for_the_release() -> None:
    template = behind_cloudfront()
    lookups = template.find_resources(
        "AWS::CloudFormation::CustomResource", {"Properties": {"Name": "n8n-eks-n8n"}}
    )
    (resource,) = lookups.values()
    release = [
        key
        for key, value in template.find_resources(
            "Custom::AWSCDK-EKS-HelmChart"
        ).items()
        if value["Properties"]["Release"] == "n8n"
    ]
    assert release[0] in resource["DependsOn"]


def test_cloudfront_carries_the_edge_wall_and_the_domain() -> None:
    template = behind_cloudfront()
    template.has_resource_properties(
        "AWS::CloudFront::Distribution",
        {
            "DistributionConfig": Match.object_like(
                {
                    "Aliases": ["n8n.example.com"],
                    "DefaultCacheBehavior": Match.object_like(
                        {
                            "LambdaFunctionAssociations": Match.array_with(
                                [Match.object_like({"EventType": "viewer-request"})]
                            )
                        }
                    ),
                }
            )
        },
    )
    template.has_resource_properties("AWS::Route53::RecordSet", {"Type": "A"})
    template.has_resource_properties("AWS::Route53::RecordSet", {"Type": "AAAA"})
    template.has_resource_properties(
        "AWS::Cognito::UserPoolClient", {"GenerateSecret": False}
    )
    assert "IngressClassParams" in manifests(template)
    assert '"scheme":"internal"' in manifests(template).replace("\\", "")


def test_cloudfront_in_another_region_uses_the_us_east_1_stack() -> None:
    app = _cloudfront_app({"aws": {"region": "eu-west-3"}})
    names = sorted(c.stack_name for c in app.node.children if isinstance(c, cdk.Stack))
    assert "n8n-eks-edge" in names
    stack(app, "-n8n").resource_count_is("AWS::CloudFront::Distribution", 1)


def test_the_domain_points_at_the_controller_alb_without_cloudfront() -> None:
    template = new_cluster()
    template.has_resource_properties(
        "AWS::Route53::RecordSet",
        {
            "Name": "n8n.example.com",
            "Type": "A",
            "AliasTarget": Match.object_like(
                {"HostedZoneId": {"Fn::GetAtt": [Match.any_value(), "ZoneId"]}}
            ),
        },
    )


def test_a_web_acl_on_the_alb_is_set_by_annotation() -> None:
    app = _app(_data("eks-new-cluster", {"ingress": {"waf": {"kind": "managed"}}}))
    template = stack(app, "-n8n")
    template.has_resource_properties("AWS::WAFv2::WebACL", {"Scope": "REGIONAL"})
    assert "wafv2-acl-arn" in values_of(template)


def test_dashboard_covers_cloudfront_and_the_firewalls_on_eks() -> None:
    from n8n_on_aws.cdk.dashboard import DashboardBuilder, unmonitored

    app = _cloudfront_app(
        {
            "ingress": {
                "cloudfront": {"waf": {"kind": "managed"}},
                "waf": {"kind": "managed"},
            },
            "observability": {"dashboard": {"enabled": True}},
        }
    )
    service = app.node.find_child("n8n-eks-n8n")
    builder = getattr(service, "operations", None)
    assert isinstance(builder, DashboardBuilder)
    assert unmonitored(app, builder) == []
    titles = builder.titles
    for title in ("Ingress: CloudFront", "Ingress: load balancer", "Kubernetes"):
        assert title in titles
    assert any(t.startswith("Firewall") for t in titles)
