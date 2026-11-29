"""The overview dashboard across deployments (the AWS CLI is stubbed)."""

from __future__ import annotations

import io
import json
import subprocess
from typing import Any

from n8n_on_aws import cli, overview

ACCOUNT = "111122223333"
REGION = "eu-west-3"


def _stack(name: str, deployment: str | None, **outputs: str) -> dict[str, Any]:
    stack: dict[str, Any] = {
        "StackName": name,
        "StackId": f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/{name}/abc",
        "StackStatus": "CREATE_COMPLETE",
        "Tags": [{"Key": overview.TAG, "Value": deployment}] if deployment else [],
        "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items()],
    }
    return stack


def _resource(kind: str, ident: str) -> dict[str, str]:
    return {"ResourceType": kind, "PhysicalResourceId": ident}


def _service_resources(name: str, edge: bool = True) -> list[dict[str, str]]:
    resources = [
        _resource("AWS::CloudWatch::Alarm", f"{name}-database-cpu"),
        _resource("AWS::CloudWatch::Alarm", f"{name}-origin-updater-errors"),
        _resource(
            "AWS::ECS::Service",
            f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/{name}-cluster/{name}-main",
        ),
        _resource("AWS::Lambda::Function", f"{name}-glue"),
    ]
    if not edge:
        resources.append(
            _resource(
                "AWS::ElasticLoadBalancingV2::LoadBalancer",
                f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT}:"
                f"loadbalancer/app/{name}/50dc6c495c0c9188",
            )
        )
    return resources


class FakeAws:
    """Answers the AWS CLI calls of the overview from a small in-memory account."""

    def __init__(
        self,
        stacks: list[dict[str, Any]],
        resources: dict[str, list[dict[str, str]]],
        dashboards: int = 0,
        fail_on: str | None = None,
    ) -> None:
        self.stacks = stacks
        self.resources = resources
        self.dashboards = dashboards
        self.fail_on = fail_on
        self.existing: list[str] = []
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        verb = command[1:3]
        if command[1:3] == ["configure", "get"]:
            return self._ok(REGION)
        if self.fail_on and self.fail_on in " ".join(command):
            return subprocess.CompletedProcess(command, 255, "", "AccessDenied")
        if verb == ["cloudformation", "describe-stacks"]:
            return self._ok(json.dumps({"Stacks": self.stacks}))
        if verb == ["cloudformation", "list-stack-resources"]:
            name = command[command.index("--stack-name") + 1]
            summaries = self.resources.get(name, [])
            return self._ok(json.dumps({"StackResourceSummaries": summaries}))
        if verb == ["cloudwatch", "list-dashboards"]:
            names = [f"d{i}" for i in range(self.dashboards)] + self.existing
            entries = [{"DashboardName": n} for n in names]
            return self._ok(json.dumps({"DashboardEntries": entries}))
        return self._ok("{}")

    @staticmethod
    def _ok(text: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, text, "")

    def calls(self, verb: str) -> list[list[str]]:
        return [c for c in self.commands if c[1:3] == verb.split()]


def _account() -> FakeAws:
    """``prod`` and ``prod-eu`` share a prefix; ``dev`` is on a load balancer."""
    stacks = [
        _stack("prod-n8n", "prod", Url="https://prod.example", DistributionId="EDIST1"),
        _stack("prod-eu-n8n", "prod-eu", DashboardUrl="https://console/prod-eu"),
        _stack("dev-n8n", "dev"),
        _stack("prod-data", "prod"),
        _stack("dev-data", "dev"),
        _stack("unrelated", None),
    ]
    resources = {
        "prod-n8n": _service_resources("prod"),
        "prod-eu-n8n": _service_resources("prod-eu"),
        "dev-n8n": _service_resources("dev", edge=False),
        "prod-data": [_resource("AWS::RDS::DBCluster", "prod-aurora")],
        "dev-data": [_resource("AWS::RDS::DBInstance", "dev-postgres")],
    }
    return FakeAws(stacks, resources)


def _discover(aws: FakeAws) -> list[overview.Deployment]:
    return overview.discover(overview.AwsCli(REGION, aws))


def _run(argv: list[str], aws: FakeAws) -> tuple[int, str]:
    args = cli.build_parser().parse_args(["overview", *argv])
    args.runner = aws
    out = io.StringIO()
    return args.func(args, out), out.getvalue()


def test_lists_every_tagged_deployment_and_nothing_else() -> None:
    found = _discover(_account())
    assert [d.name for d in found] == ["dev", "prod", "prod-eu"]


def test_alarms_are_exact_not_matched_by_prefix() -> None:
    by_name = {d.name: d for d in _discover(_account())}
    assert by_name["prod"].alarms == ["prod-database-cpu", "prod-origin-updater-errors"]
    assert by_name["prod-eu"].alarms == [
        "prod-eu-database-cpu",
        "prod-eu-origin-updater-errors",
    ]


def test_reads_services_ingress_database_and_links() -> None:
    by_name = {d.name: d for d in _discover(_account())}
    prod, dev = by_name["prod"], by_name["dev"]
    assert prod.services == [("prod-cluster", "prod-main")]
    assert prod.distribution_id == "EDIST1"
    assert prod.url == "https://prod.example"
    assert prod.database == ("cluster", "prod-aurora")
    assert dev.load_balancer == "app/dev/50dc6c495c0c9188"
    assert dev.database == ("instance", "dev-postgres")
    assert by_name["prod-eu"].dashboard_url == "https://console/prod-eu"
    assert prod.account == ACCOUNT


def test_stack_being_deleted_is_skipped() -> None:
    aws = _account()
    aws.stacks[0]["StackStatus"] = "DELETE_IN_PROGRESS"
    assert [d.name for d in _discover(aws)] == ["dev", "prod-eu"]


def test_body_has_one_header_per_deployment() -> None:
    found = _discover(_account())
    body = overview.build_body(found, REGION)
    headers = [
        w
        for w in body["widgets"]
        if w["type"] == "text" and w["properties"]["markdown"].startswith("## ")
    ]
    assert [h["properties"]["markdown"].split("\n")[0] for h in headers] == [
        "## dev",
        "## prod",
        "## prod-eu",
    ]
    ys = [h["y"] for h in headers]
    assert ys == sorted(set(ys))


def test_header_links_editor_dashboard_and_cost_explorer() -> None:
    found = {d.name: d for d in _discover(_account())}
    body = overview.build_body([found["prod"], found["prod-eu"]], REGION)
    text = json.dumps(body)
    assert "https://prod.example" in text
    assert "https://console/prod-eu" in text
    assert "n8n-on-aws:deployment = prod-eu" in text


def test_cloudfront_widgets_query_us_east_1() -> None:
    found = {d.name: d for d in _discover(_account())}
    body = overview.build_body([found["prod"]], REGION)
    cloudfront = [
        w
        for w in body["widgets"]
        if w["type"] == "metric"
        and w["properties"]["metrics"][0][0] == "AWS/CloudFront"
    ]
    assert len(cloudfront) == 1
    assert cloudfront[0]["properties"]["region"] == "us-east-1"
    assert "EDIST1" in json.dumps(cloudfront[0])


def test_load_balancer_widgets_use_the_deployment_region() -> None:
    found = {d.name: d for d in _discover(_account())}
    body = overview.build_body([found["dev"]], REGION)
    alb = [
        w
        for w in body["widgets"]
        if w["type"] == "metric"
        and w["properties"]["metrics"][0][0] == "AWS/ApplicationELB"
    ]
    assert alb[0]["properties"]["region"] == REGION
    assert "app/dev/50dc6c495c0c9188" in json.dumps(alb[0])


def test_alarm_widget_lists_arns() -> None:
    found = {d.name: d for d in _discover(_account())}
    body = overview.build_body([found["prod"]], REGION)
    alarm = next(w for w in body["widgets"] if w["type"] == "alarm")
    assert alarm["properties"]["alarms"] == [
        f"arn:aws:cloudwatch:{REGION}:{ACCOUNT}:alarm:prod-database-cpu",
        f"arn:aws:cloudwatch:{REGION}:{ACCOUNT}:alarm:prod-origin-updater-errors",
    ]


def test_missing_resources_become_notes_never_gaps() -> None:
    aws = FakeAws([_stack("bare-n8n", "bare")], {"bare-n8n": []})
    body = overview.build_body(_discover(aws), REGION)
    notes = [
        w["properties"]["markdown"] for w in body["widgets"] if w["type"] == "text"
    ]
    text = "\n".join(notes)
    assert "No alarm found" in text
    assert "No ECS service found" in text
    assert "No CloudFront distribution or load balancer found" in text
    assert "Not monitored here" in text
    assert all(w["width"] <= overview.WIDTH for w in body["widgets"])


def test_empty_account_gets_a_note() -> None:
    body = overview.build_body([], REGION)
    assert len(body["widgets"]) == 1
    assert (
        "No n8n-on-aws deployment found" in body["widgets"][0]["properties"]["markdown"]
    )


def test_cost_finding_only_beyond_three_dashboards() -> None:
    assert overview.cost_finding(2) is None
    finding = overview.cost_finding(3)
    assert finding is not None and finding.code == "F10" and finding.level == "info"
    assert "4 dashboards" in finding.message


def test_overview_itself_is_not_counted_twice() -> None:
    aws = _account()
    aws.dashboards = 2
    aws.existing = [overview.DASHBOARD_NAME]
    code, text = _run([], aws)
    assert code == cli.EXIT_OK
    assert "F10" not in text


def test_cli_dry_run_writes_nothing() -> None:
    aws = _account()
    code, text = _run(["--format", "json"], aws)
    assert code == cli.EXIT_OK
    assert "3 deployment(s) in eu-west-3" in text
    assert "Dry run" in text
    assert aws.calls("cloudwatch put-dashboard") == []


def test_cli_deploy_puts_the_dashboard_with_the_body() -> None:
    aws = _account()
    code, text = _run(["--deploy"], aws)
    assert code == cli.EXIT_OK
    (call,) = aws.calls("cloudwatch put-dashboard")
    assert call[call.index("--dashboard-name") + 1] == overview.DASHBOARD_NAME
    body = json.loads(call[call.index("--dashboard-body") + 1])
    assert len(body["widgets"]) == 1 + 3 * 5
    assert "Dashboard written" in text


def test_cli_deploy_reports_the_cost_beyond_three_dashboards() -> None:
    aws = _account()
    aws.dashboards = 3
    code, text = _run(["--deploy"], aws)
    assert code == cli.EXIT_OK
    assert "F10" in text


def test_cli_delete_removes_only_the_overview() -> None:
    aws = _account()
    code, text = _run(["--delete"], aws)
    assert code == cli.EXIT_OK
    (call,) = aws.calls("cloudwatch delete-dashboards")
    assert call[call.index("--dashboard-names") + 1] == overview.DASHBOARD_NAME
    assert aws.calls("cloudformation describe-stacks") == []
    assert "Deleted" in text


def test_cli_deploy_and_delete_exclude_each_other() -> None:
    code, _ = _run(["--deploy", "--delete"], _account())
    assert code == cli.EXIT_USAGE


def test_cli_explicit_region_is_used() -> None:
    aws = _account()
    _run(["--region", "us-west-2"], aws)
    describe = aws.calls("cloudformation describe-stacks")[0]
    assert describe[describe.index("--region") + 1] == "us-west-2"
    assert aws.calls("configure get") == []


def test_cli_stops_with_a_message_when_aws_fails() -> None:
    aws = _account()
    aws.fail_on = "describe-stacks"
    code, text = _run([], aws)
    assert code == cli.EXIT_INVALID
    assert "AccessDenied" in text


def test_cli_without_a_region_is_a_usage_error() -> None:
    class NoRegion(FakeAws):
        def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
            if command[1:3] == ["configure", "get"]:
                return subprocess.CompletedProcess(command, 1, "", "")
            return super().__call__(command)

    code, text = _run([], NoRegion([], {}))
    assert code == cli.EXIT_USAGE
    assert "no region" in text


def test_service_widget_has_a_metric_that_exists_without_container_insights() -> None:
    found = {d.name: d for d in _discover(_account())}
    body = overview.build_body([found["prod"]], REGION)
    graph = next(
        w
        for w in body["widgets"]
        if w["type"] == "metric" and w["properties"]["metrics"][0][0] == "AWS/ECS"
    )
    names = [(m[0], m[1]) for m in graph["properties"]["metrics"]]
    assert ("AWS/ECS", "CPUUtilization") in names
    assert ("ECS/ContainerInsights", "RunningTaskCount") in names
    assert "prod-cluster" in json.dumps(graph)
