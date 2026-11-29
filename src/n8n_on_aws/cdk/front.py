"""CloudFront in front of n8n, shared by the ECS and the EKS service stacks.

The stacks differ only in the origin: an ALB that CDK creates, a task, or an ALB
that the AWS Load Balancer Controller creates and a lookup finds. The distribution,
the edge login wall, the edge firewall and the Cognito pool are the same.
"""

from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_ssm as ssm
from aws_cdk import aws_wafv2 as wafv2
from aws_cdk import custom_resources as cr

from ..config.models import Deployment
from ..plan import Plan
from . import metrics as n8n_metrics
from .edge import (
    EDGE_REGION,
    EdgeStack,
    edge_auth_function,
    edge_auth_parameter,
    needs_edge_auth,
)
from .shared import build_cognito
from .waf import needs_edge_waf, web_acl

_PRICE_CLASS = {
    "100": cloudfront.PriceClass.PRICE_CLASS_100,
    "200": cloudfront.PriceClass.PRICE_CLASS_200,
    "all": cloudfront.PriceClass.PRICE_CLASS_ALL,
}


class EdgeFront(cdk.Stack):
    """Base of the n8n service stacks: what puts CloudFront in front of n8n."""

    d: Deployment
    plan: Plan
    edge: EdgeStack | None
    zone: route53.IHostedZone | None
    distribution: cloudfront.Distribution | None
    edge_acl: wafv2.CfnWebACL | None
    auth_function: lambda_.Function | None

    def _distribution(self, origin: cloudfront.IOrigin) -> None:
        """CloudFront in front of ``origin``, with the edge wall and firewall."""
        d = self.d
        spec = d.ingress.cloudfront
        certificate: acm.ICertificate | None = None
        if d.ingress.domain:
            cert_spec = d.ingress.certificate
            if cert_spec.kind == "existing":
                certificate = acm.Certificate.from_certificate_arn(
                    self, "EdgeCertificate", cert_spec.arn
                )
            elif self.edge is not None:
                certificate = self.edge.certificate
            else:  # this stack is itself in us-east-1
                certificate = acm.Certificate(
                    self,
                    "EdgeCertificate",
                    domain_name=d.ingress.domain,
                    validation=acm.CertificateValidation.from_dns(self.zone),
                )
        additional: dict[str, cloudfront.BehaviorOptions] = {}
        if self._serves_metrics():
            # n8n serves /metrics without authentication: answer 404 at the edge.
            hide = cloudfront.Function(
                self,
                "EdgeHideMetrics",
                comment="404 for n8n's unauthenticated /metrics",
                code=cloudfront.FunctionCode.from_inline(
                    "function handler(event) {"
                    " return {statusCode: 404, statusDescription: 'Not Found'}; }"
                ),
                runtime=cloudfront.FunctionRuntime.JS_2_0,
            )
            additional[f"{n8n_metrics.METRICS_PATH}*"] = cloudfront.BehaviorOptions(
                origin=origin,
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
                cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                function_associations=[
                    cloudfront.FunctionAssociation(
                        function=hide,
                        event_type=cloudfront.FunctionEventType.VIEWER_REQUEST,
                    )
                ],
            )

        def behavior(
            edge_lambdas: list[cloudfront.EdgeLambda] | None = None,
        ) -> cloudfront.BehaviorOptions:
            return cloudfront.BehaviorOptions(
                origin=origin,
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER,
                compress=True,
                edge_lambdas=edge_lambdas,
            )

        wall: list[cloudfront.EdgeLambda] | None = None
        if needs_edge_auth(d):
            # Public paths get behaviors of their own, without the function: external
            # callers pass, and webhook traffic pays for no Lambda@Edge invocation.
            for path in self.plan.public_paths:
                additional.setdefault(path, behavior())
            wall = [
                cloudfront.EdgeLambda(
                    function_version=self._edge_auth_version(),
                    event_type=cloudfront.LambdaEdgeEventType.VIEWER_REQUEST,
                )
            ]
        self.distribution = cloudfront.Distribution(
            self,
            "Distribution",
            comment=f"n8n {d.name}",
            default_behavior=behavior(wall),
            additional_behaviors=additional or None,
            domain_names=[d.ingress.domain] if d.ingress.domain else None,
            certificate=certificate,
            web_acl_id=self._edge_acl(),
            price_class=_PRICE_CLASS[spec.price_class],
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
        )

    def _edge_acl(self) -> str | None:
        """The CloudFront web ACL: existing, from the us-east-1 stack, or here."""
        d = self.d
        waf = d.ingress.cloudfront.waf
        if waf.kind == "existing":
            return waf.arn
        if not needs_edge_waf(d):
            return None
        if self.edge is not None and self.edge.web_acl is not None:
            self.edge_acl = self.edge.web_acl
        else:
            self.edge_acl = web_acl(self, d, "CLOUDFRONT")
        return self.edge_acl.attr_arn

    def _edge_auth_version(self) -> lambda_.IVersion:
        """The login-wall function: from the us-east-1 stack, or from this one."""
        if self.edge is not None and self.edge.auth_function is not None:
            return lambda_.Version.from_version_arn(
                self,
                "EdgeAuthVersion",
                self.edge.auth_function.current_version.edge_arn,
            )
        self.auth_function = edge_auth_function(self, self.d)
        return self.auth_function.current_version

    def _edge_auth_config(self) -> None:
        """Write the user pool and app client where the edge function reads them."""
        d = self.d
        pool, client, domain = self._cognito()
        spec = d.auth.cognito
        if spec.kind == "existing":
            host = (
                spec.domain
                if "." in spec.domain
                else f"{spec.domain}.auth.{self.region}.amazoncognito.com"
            )
        else:
            host = f"{domain.domain_name}.auth.{self.region}.amazoncognito.com"
        name = edge_auth_parameter(d)
        value = self.to_json_string(
            {
                "userPoolId": pool.user_pool_id,
                "clientId": client.user_pool_client_id,
                "cognitoDomain": host,
                "region": self.region,
            }
        )
        if self.edge is None:  # this stack is in us-east-1 with the function
            ssm.StringParameter(
                self, "EdgeAuthConfig", parameter_name=name, string_value=value
            )
            return

        # The parameter belongs to the us-east-1 stack, deleted after this one; the
        # writer only fills it in, so nothing runs (and logs) at delete time.
        def put() -> cr.AwsSdkCall:
            return cr.AwsSdkCall(
                service="SSM",
                action="putParameter",
                region=EDGE_REGION,
                parameters={
                    "Name": name,
                    "Value": value,
                    "Type": "String",
                    "Overwrite": True,
                },
                physical_resource_id=cr.PhysicalResourceId.of(name),
            )

        log_group = self._function_logs("EdgeAuthConfigLogs")
        writer = cr.AwsCustomResource(
            self,
            "EdgeAuthConfig",
            on_create=put(),
            on_update=put(),
            policy=cr.AwsCustomResourcePolicy.from_statements(
                [
                    iam.PolicyStatement(
                        actions=["ssm:PutParameter"],
                        resources=[
                            f"arn:{self.partition}:ssm:{EDGE_REGION}:{self.account}"
                            f":parameter{name}"
                        ],
                    )
                ]
            ),
            install_latest_aws_sdk=False,
            log_group=log_group,
        )
        writer.node.add_dependency(log_group)

    def _serves_metrics(self) -> bool:
        """True when n8n answers on /metrics, which must not reach the internet."""
        return self.d.n8n.metrics or self.plan.metrics_agent

    def _function_logs(self, construct_id: str) -> logs.LogGroup:
        """A log group deleted with the stack, unlike Lambda's implicit ones."""
        return logs.LogGroup(
            self,
            construct_id,
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )

    def _cognito(
        self,
    ) -> tuple[cognito.IUserPool, cognito.IUserPoolClient, cognito.IUserPoolDomain]:
        return build_cognito(self, self.d)
