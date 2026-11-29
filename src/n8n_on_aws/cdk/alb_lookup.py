"""Find the ALB that the AWS Load Balancer Controller creates for the n8n release.

On EKS, CDK does not own the load balancer: the controller creates it from the
Ingresses after the Helm release, which ``helm --wait`` does not wait for. The
stack gives the ALB a fixed name, then this custom resource polls
``DescribeLoadBalancers`` until the ALB is active, and returns its ARN, DNS name and
hosted zone, for the CloudFront origin and the DNS record.
"""

from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import custom_resources as cr
from constructs import Construct

# Marker in construct paths: the coverage check of the dashboard skips these
# functions, which run at deployment only.
LOOKUP_ID = "AlbLookup"

_ON_EVENT = """
def handler(event, context):
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": event["PhysicalResourceId"]}
    return {"PhysicalResourceId": event["ResourceProperties"]["Name"]}
"""

_IS_COMPLETE = """
import boto3

def handler(event, context):
    if event["RequestType"] == "Delete":
        return {"IsComplete": True}
    name = event["ResourceProperties"]["Name"]
    client = boto3.client("elbv2")
    try:
        found = client.describe_load_balancers(Names=[name])["LoadBalancers"]
    except client.exceptions.LoadBalancerNotFoundException:
        print(f"{name}: not created yet")
        return {"IsComplete": False}
    balancer = found[0]
    state = balancer["State"]["Code"]
    if state != "active":
        print(f"{name}: {state}")
        return {"IsComplete": False}
    return {
        "IsComplete": True,
        "Data": {
            "Arn": balancer["LoadBalancerArn"],
            "DnsName": balancer["DNSName"],
            "ZoneId": balancer["CanonicalHostedZoneId"],
        },
    }
"""


class AlbLookup(Construct):
    """The ARN, DNS name and hosted zone of the ALB named ``name``, once active."""

    def __init__(
        self, scope: Construct, construct_id: str, *, name: str, revision: str
    ) -> None:
        super().__init__(scope, construct_id)

        def function(handler_id: str, code: str) -> lambda_.Function:
            log_group = logs.LogGroup(
                self,
                f"{handler_id}Logs",
                retention=logs.RetentionDays.ONE_WEEK,
                removal_policy=cdk.RemovalPolicy.DESTROY,
            )
            created = lambda_.Function(
                self,
                handler_id,
                runtime=lambda_.Runtime.PYTHON_3_13,
                handler="index.handler",
                code=lambda_.Code.from_inline(code),
                timeout=cdk.Duration.seconds(30),
                log_group=log_group,
            )
            created.node.add_dependency(log_group)
            return created

        on_event = function("OnEvent", _ON_EVENT)
        is_complete = function("IsComplete", _IS_COMPLETE)
        is_complete.add_to_role_policy(
            iam.PolicyStatement(
                actions=["elasticloadbalancing:DescribeLoadBalancers"],
                resources=["*"],
            )
        )
        framework_logs = logs.LogGroup(
            self,
            "ProviderLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )
        provider = cr.Provider(
            self,
            "Provider",
            on_event_handler=on_event,
            is_complete_handler=is_complete,
            query_interval=cdk.Duration.seconds(20),
            total_timeout=cdk.Duration.minutes(20),
            log_group=framework_logs,
        )
        provider.node.add_dependency(framework_logs)
        # A new revision (scheme, name) makes an update look again.
        self.resource = cdk.CustomResource(
            self,
            "Resource",
            service_token=provider.service_token,
            properties={"Name": name, "Revision": revision},
        )
        self.arn = self.resource.get_att_string("Arn")
        self.dns_name = self.resource.get_att_string("DnsName")
        self.zone_id = self.resource.get_att_string("ZoneId")
