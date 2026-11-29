"""One CloudWatch dashboard across all deployments of an account and region.

A dashboard cannot carry tags, so the deployments are found through their stacks:
every stack carries the ``n8n-on-aws:deployment`` tag, and the one named ``<name>-n8n``
holds the alarms, the services and the ingress. The identifiers come from the stack
outputs and resources, never from a name prefix, so ``prod`` never picks up
``prod-eu``.

Everything goes through the AWS CLI with an injectable runner, like
:mod:`n8n_on_aws.wizard.lookups`: no AWS SDK, and the tests stub the runner. The
dashboard is written with ``put-dashboard`` and belongs to no deployment stack, so
``destroy`` leaves it alone and ``overview --delete`` removes it.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from pydantic import BaseModel

from .config.rules import Finding
from .wizard.lookups import Runner, _run

TAG = "n8n-on-aws:deployment"
DASHBOARD_NAME = "n8n-on-aws-overview"
WIDTH = 24
EDGE_REGION = "us-east-1"
FREE_DASHBOARDS = 3
DASHBOARD_USD = 3


class OverviewError(Exception):
    """An AWS call failed; the message says which one."""


class Deployment(BaseModel):
    """What the overview needs to know about one deployment."""

    name: str
    region: str
    partition: str = "aws"
    account: str = ""
    url: str | None = None
    dashboard_url: str | None = None
    alarms: list[str] = []
    services: list[tuple[str, str]] = []  # (cluster, service)
    distribution_id: str | None = None
    load_balancer: str | None = None  # app/<name>/<id>
    database: tuple[str, str] | None = None  # ("cluster" | "instance", identifier)


class AwsCli:
    """Runs ``aws`` and parses its JSON; raises :class:`OverviewError` on failure."""

    def __init__(self, region: str, runner: Runner | None = None) -> None:
        self.region = region
        self.runner = runner or _run

    def call(self, *arguments: str) -> Any:
        command = ["aws", *arguments, "--region", self.region, "--output", "json"]
        try:
            result = self.runner(command)
        except (OSError, subprocess.SubprocessError) as error:
            raise OverviewError(f"cannot run the AWS CLI: {error}") from error
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise OverviewError(f"aws {' '.join(arguments[:2])} failed: {detail}")
        try:
            return json.loads(result.stdout or "null")
        except json.JSONDecodeError as error:
            raise OverviewError(f"aws {arguments[0]} returned no JSON") from error


def _outputs(stack: dict[str, Any]) -> dict[str, str]:
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def _resources(cli: AwsCli, stack_name: str) -> list[dict[str, Any]]:
    data = cli.call(
        "cloudformation", "list-stack-resources", "--stack-name", stack_name
    )
    return list((data or {}).get("StackResourceSummaries", []))


def discover(cli: AwsCli) -> list[Deployment]:
    """The deployments of the region, found by the tag of their ``<name>-n8n`` stack."""
    data = cli.call("cloudformation", "describe-stacks")
    found: list[Deployment] = []
    for stack in (data or {}).get("Stacks", []):
        tags = {t["Key"]: t["Value"] for t in stack.get("Tags", [])}
        name = tags.get(TAG)
        if not name or stack.get("StackName") != f"{name}-n8n":
            continue
        if stack.get("StackStatus", "").startswith("DELETE"):
            continue
        parts = stack.get("StackId", "").split(":")
        outputs = _outputs(stack)
        deployment = Deployment(
            name=name,
            region=cli.region,
            partition=parts[1] if len(parts) > 1 else "aws",
            account=parts[4] if len(parts) > 4 else "",
            url=outputs.get("Url"),
            dashboard_url=outputs.get("DashboardUrl"),
            distribution_id=outputs.get("DistributionId"),
        )
        _read_service_stack(deployment, _resources(cli, stack["StackName"]))
        _read_data_stack(cli, deployment, data["Stacks"])
        found.append(deployment)
    return sorted(found, key=lambda d: d.name)


def _read_service_stack(
    deployment: Deployment, resources: list[dict[str, Any]]
) -> None:
    for resource in resources:
        kind, ident = (
            resource.get("ResourceType"),
            resource.get("PhysicalResourceId", ""),
        )
        if kind == "AWS::CloudWatch::Alarm":
            deployment.alarms.append(ident)
        elif kind == "AWS::ECS::Service":
            _, _, tail = ident.partition(":service/")
            cluster, _, service = tail.partition("/")
            if cluster and service:
                deployment.services.append((cluster, service))
        elif kind == "AWS::ElasticLoadBalancingV2::LoadBalancer":
            _, _, tail = ident.partition(":loadbalancer/")
            deployment.load_balancer = tail or None
    deployment.alarms.sort()
    deployment.services.sort()


def _read_data_stack(
    cli: AwsCli, deployment: Deployment, stacks: list[dict[str, Any]]
) -> None:
    name = f"{deployment.name}-data"
    if not any(s.get("StackName") == name for s in stacks):
        return
    instances: list[str] = []
    for resource in _resources(cli, name):
        kind, ident = resource.get("ResourceType"), resource.get("PhysicalResourceId")
        if kind == "AWS::RDS::DBCluster" and ident:
            deployment.database = ("cluster", ident)
        elif kind == "AWS::RDS::DBInstance" and ident:
            instances.append(ident)
    if deployment.database is None and instances:
        deployment.database = ("instance", sorted(instances)[0])


def _text(markdown: str, y: int, height: int = 2, width: int = WIDTH) -> dict[str, Any]:
    return {
        "type": "text",
        "x": 0,
        "y": y,
        "width": width,
        "height": height,
        "properties": {"markdown": markdown},
    }


def _graph(
    title: str,
    metrics: list[list[Any]],
    x: int,
    y: int,
    region: str,
    period: int = 300,
) -> dict[str, Any]:
    return {
        "type": "metric",
        "x": x,
        "y": y,
        "width": 6,
        "height": 6,
        "properties": {
            "title": title,
            "metrics": metrics,
            "view": "timeSeries",
            "stat": "Average",
            "period": period,
            "region": region,
        },
    }


def _note(title: str, message: str, x: int, y: int) -> dict[str, Any]:
    widget = _text(f"**{title}**\n\n{message}", y, height=6, width=6)
    widget["x"] = x
    return widget


def _header(d: Deployment, y: int) -> dict[str, Any]:
    links = []
    if d.url:
        links.append(f"[editor]({d.url})")
    if d.dashboard_url:
        links.append(f"[dashboard]({d.dashboard_url})")
    links.append(
        "[Cost Explorer](https://us-east-1.console.aws.amazon.com/costmanagement/"
        f"home#/cost-explorer): filter on the tag `{TAG} = {d.name}`"
    )
    return _text(f"## {d.name}\n\n" + " · ".join(links), y)


def _alarms(d: Deployment, y: int) -> dict[str, Any]:
    if not d.alarms:
        return _note("Alarms", "No alarm found in the stack.", 0, y)
    arns = [
        f"arn:{d.partition}:cloudwatch:{d.region}:{d.account}:alarm:{a}"
        for a in d.alarms
    ]
    return {
        "type": "alarm",
        "x": 0,
        "y": y,
        "width": 6,
        "height": 6,
        "properties": {"title": "Alarms", "alarms": arns},
    }


def _tasks(d: Deployment, y: int) -> dict[str, Any]:
    if not d.services:
        return _note("Services", "No ECS service found in the stack.", 6, y)
    metrics: list[list[Any]] = []
    for cluster, service in d.services:
        dims = ["ClusterName", cluster, "ServiceName", service]
        metrics.append(
            ["AWS/ECS", "CPUUtilization", *dims, {"label": f"{service} CPU %"}]
        )
        metrics.append(
            [
                "ECS/ContainerInsights",
                "RunningTaskCount",
                *dims,
                {"label": f"{service} tasks", "yAxis": "right"},
            ]
        )
    title = "Service CPU and running tasks (tasks need Container Insights)"
    return _graph(title, metrics, 6, y, d.region)


def _ingress(d: Deployment, y: int) -> dict[str, Any]:
    if d.distribution_id:
        dims = ["DistributionId", d.distribution_id, "Region", "Global"]
        metrics: list[list[Any]] = [
            ["AWS/CloudFront", "Requests", *dims, {"stat": "Sum", "label": "requests"}],
            [
                "AWS/CloudFront",
                "5xxErrorRate",
                *dims,
                {"label": "5xx %", "yAxis": "right"},
            ],
        ]
        return _graph("CloudFront requests and 5xx", metrics, 12, y, EDGE_REGION)
    if d.load_balancer:
        dims = ["LoadBalancer", d.load_balancer]
        metrics = [
            ["AWS/ApplicationELB", "RequestCount", *dims, {"stat": "Sum"}],
            [
                "AWS/ApplicationELB",
                "HTTPCode_Target_5XX_Count",
                *dims,
                {"stat": "Sum", "label": "target 5xx", "yAxis": "right"},
            ],
        ]
        return _graph("Load balancer requests and 5xx", metrics, 12, y, d.region)
    return _note("Ingress", "No CloudFront distribution or load balancer found.", 12, y)


def _database(d: Deployment, y: int) -> dict[str, Any]:
    if d.database is None:
        return _note(
            "Database", "Not monitored here: no database in the data stack.", 18, y
        )
    kind, ident = d.database
    if kind == "cluster":
        dims = ["DBClusterIdentifier", ident]
        metrics: list[list[Any]] = [
            ["AWS/RDS", "ServerlessDatabaseCapacity", *dims, {"label": "ACU"}],
            ["AWS/RDS", "CPUUtilization", *dims, {"label": "CPU %", "yAxis": "right"}],
        ]
        return _graph("Database capacity and CPU", metrics, 18, y, d.region)
    dims = ["DBInstanceIdentifier", ident]
    metrics = [
        ["AWS/RDS", "CPUUtilization", *dims, {"label": "CPU %"}],
        [
            "AWS/RDS",
            "DatabaseConnections",
            *dims,
            {"label": "connections", "yAxis": "right"},
        ],
    ]
    return _graph("Database CPU and connections", metrics, 18, y, d.region)


def build_body(deployments: list[Deployment], region: str) -> dict[str, Any]:
    """The dashboard body: a title, then one header and one row of graphs each."""
    widgets: list[dict[str, Any]] = []
    if not deployments:
        widgets.append(_text(f"No n8n-on-aws deployment found in {region}.", 0))
        return {"widgets": widgets}
    widgets.append(
        _text(
            f"# n8n-on-aws deployments in {region}\n\n"
            f"{len(deployments)} found by the `{TAG}` tag. Run "
            "`n8n-on-aws overview --deploy` again after adding or removing one.",
            0,
        )
    )
    y = 2
    for d in deployments:
        widgets.append(_header(d, y))
        widgets.extend(
            [
                _alarms(d, y + 2),
                _tasks(d, y + 2),
                _ingress(d, y + 2),
                _database(d, y + 2),
            ]
        )
        y += 8
    return {"widgets": widgets}


def count_other_dashboards(cli: AwsCli) -> int:
    """Dashboards of the region other than the overview, which may not exist yet."""
    data = cli.call("cloudwatch", "list-dashboards")
    entries = (data or {}).get("DashboardEntries", [])
    return sum(e.get("DashboardName") != DASHBOARD_NAME for e in entries)


def cost_finding(others: int) -> Finding | None:
    """``F10``: the overview is one more dashboard, billed beyond the first 3."""
    total = others + 1
    if total <= FREE_DASHBOARDS:
        return None
    return Finding(
        level="info",
        code="F10",
        path=f"dashboard {DASHBOARD_NAME}",
        message=(
            f"the account holds {total} dashboards with the overview; each one "
            f"beyond the first {FREE_DASHBOARDS} costs ${DASHBOARD_USD} a month"
        ),
        hint="delete it with `n8n-on-aws overview --delete` if you do not need it",
    )


def put(cli: AwsCli, body: dict[str, Any]) -> None:
    cli.call(
        "cloudwatch",
        "put-dashboard",
        "--dashboard-name",
        DASHBOARD_NAME,
        "--dashboard-body",
        json.dumps(body),
    )


def delete(cli: AwsCli) -> None:
    cli.call("cloudwatch", "delete-dashboards", "--dashboard-names", DASHBOARD_NAME)


def url(region: str) -> str:
    return (
        f"https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}"
        f"#dashboards/dashboard/{DASHBOARD_NAME}"
    )
