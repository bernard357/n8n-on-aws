"""One CloudWatch dashboard and the alarms of a deployment.

The dashboard is generated from what the stacks actually contain, so it follows the
configuration: each resource that exists adds its section, and an absent resource
adds nothing. Resources outside AWS get a text widget that says so. The alarms are
always created, because the dashboard shows their status; they notify only when
``observability.alarms.email`` is set.

:func:`unmonitored` lists the resources that have no widget, so a resource added to a
stack without a section fails the tests instead of going unwatched.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote

import aws_cdk as cdk
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_rds as rds
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subscriptions
from aws_cdk import aws_wafv2 as wafv2
from constructs import IConstruct

from ..config.models import Deployment
from ..plan import Plan
from . import metrics as n8n_metrics
from .alb_lookup import LOOKUP_ID
from .edge import EDGE_REGION, edge_auth_function_name
from .waf import Scope, rule_names

if TYPE_CHECKING:
    from .data import DataStack
    from .eks import EksStack
    from .network import NetworkStack
    from .service import ServiceStack

WIDTH = 24

# Resource types an operator watches. Each one in a template needs a widget.
MONITORED_TYPES = frozenset(
    {
        "AWS::AutoScaling::AutoScalingGroup",
        "AWS::CloudFront::Distribution",
        "AWS::EC2::Instance",
        "AWS::EC2::NatGateway",
        "AWS::ECS::Service",
        "AWS::EFS::FileSystem",
        "AWS::EKS::Cluster",
        "AWS::EKS::Nodegroup",
        "AWS::ElastiCache::ReplicationGroup",
        "AWS::ElastiCache::ServerlessCache",
        "AWS::ElasticLoadBalancingV2::LoadBalancer",
        "AWS::Lambda::Function",
        "AWS::RDS::DBCluster",
        "AWS::RDS::DBInstance",
        "AWS::S3::Bucket",
        "AWS::WAFv2::WebACL",
    }
)

# CDK's own helper functions: they run once at deployment, not in operation.
FRAMEWORK_MARKERS = (
    "AWS679f53fac002430cb0da5b7982bd2287",  # AwsCustomResource singleton
    "Custom::VpcRestrictDefaultSGCustomResourceProvider",
    "Custom::S3AutoDeleteObjectsCustomResourceProvider",
    "/framework-onEvent",  # custom resource Provider framework
    "LogRetention",
    "Custom::CrossRegionExport",  # cross-region references (writer and reader)
    "KubectlProvider",  # runs kubectl and helm at deployment
    "@aws-cdk--aws-eks",  # CDK's EKS helpers (handlers, providers)
    f"/{LOOKUP_ID}/",  # finds the controller's ALB at deployment
)

# Section order on the dashboard.
HEADER, HEALTH, INGRESS, FIREWALL, LOGIN = 0, 10, 20, 21, 22
JOBS, ROLES, HOSTS, KUBERNETES, PROCESS = 25, 30, 31, 32, 33
RUNNERS, LOGS = 35, 40
DATABASE, QUEUE, FILES, BACKUPS, STORAGE = 50, 60, 70, 75, 80
NETWORK, GLUE, COST = 90, 100, 110

_NOT_MONITORED = "is outside this deployment and is not monitored here."


class _Section:
    """A titled group of widget rows, and the constructs it watches."""

    def __init__(
        self, order: int, title: str, rows: list[list[cloudwatch.IWidget]]
    ) -> None:
        self.order = order
        self.title = title
        self.rows = rows


def _range(value: str) -> cdk.Duration:
    """``3h`` → a Duration (m, h, d or w)."""
    match = re.fullmatch(r"(\d+)([mhdw])", value)
    assert match is not None
    amount, unit = int(match.group(1)), match.group(2)
    if unit == "m":
        return cdk.Duration.minutes(amount)
    if unit == "h":
        return cdk.Duration.hours(amount)
    return cdk.Duration.days(amount * (7 if unit == "w" else 1))


def _text(markdown: str, height: int = 2) -> cloudwatch.TextWidget:
    return cloudwatch.TextWidget(markdown=markdown, width=WIDTH, height=height)


class DashboardBuilder:
    """Collects sections and alarms from the stacks, then builds them."""

    def __init__(
        self,
        d: Deployment,
        plan: Plan,
        network: NetworkStack,
        data: DataStack,
        service: ServiceStack | EksStack,
    ) -> None:
        self.d = d
        self.plan = plan
        self.network = network
        self.data = data
        # The ECS sections only run on ECS, the Kubernetes section only on EKS.
        self.service = cast("ServiceStack", service)
        self.kubernetes = cast("EksStack", service)
        self.region = service.region
        self.period = cdk.Duration.minutes(d.observability.dashboard.period_minutes)
        self.sections: list[_Section] = []
        self.alarms: list[cloudwatch.Alarm] = []
        self.covered: set[str] = set()
        self.dashboard: cloudwatch.Dashboard | None = None

    # ------------------------------------------------------------ plumbing

    def add(
        self,
        order: int,
        title: str,
        rows: list[list[cloudwatch.IWidget]],
        covers: Sequence[IConstruct] = (),
    ) -> None:
        """Register a section and the constructs it watches."""
        self.sections.append(_Section(order, title, rows))
        for construct in covers:
            self.covered.add(construct.node.path)

    def graphs(
        self,
        specs: Sequence[tuple[str, Sequence[cloudwatch.IMetric]]],
        height: int = 6,
        **options: Any,
    ) -> list[cloudwatch.IWidget]:
        """One row of graphs of equal width."""
        width = WIDTH // len(specs)
        options.setdefault("period", self.period)
        return [
            cloudwatch.GraphWidget(
                title=title, left=list(metrics), width=width, height=height, **options
            )
            for title, metrics in specs
        ]

    def alarm(
        self,
        construct_id: str,
        metric: cloudwatch.IMetric,
        threshold: float,
        description: str,
        *,
        evaluation_periods: int = 3,
        comparison: cloudwatch.ComparisonOperator = (
            cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD
        ),
        missing: cloudwatch.TreatMissingData = (
            cloudwatch.TreatMissingData.NOT_BREACHING
        ),
    ) -> None:
        """Declare an alarm; it is created in the n8n stack."""
        self.alarms.append(
            cloudwatch.Alarm(
                self.service,
                construct_id,
                alarm_name=f"{self.d.name}-{_kebab(construct_id)}",
                metric=metric,
                threshold=threshold,
                evaluation_periods=evaluation_periods,
                comparison_operator=comparison,
                treat_missing_data=missing,
                alarm_description=description,
            )
        )

    def console(self, path: str) -> str:
        """A link to the AWS console of this deployment's region."""
        region = self.region
        return f"https://{region}.console.aws.amazon.com/{path}?region={region}"

    # ---------------------------------------------------------------- build

    def build(self) -> None:
        """Register every section, create the alarms and the dashboard."""
        self._header()
        self._network()
        self._database()
        self._queue()
        self._files()
        self._backups()
        self._storage()
        if self.d.runtime.platform == "eks":
            self._ingress()
            self._controller_alb()
            self._firewall()
            self._login()
            self._kubernetes()
        else:
            self._ingress()
            self._firewall()
            self._login()
            self._jobs()
            self._roles()
            self._hosts()
            self._process()
            self._runners()
            self._logs()
            self._glue()
        self._cost()
        self._notify()
        self._health()
        spec = self.d.observability.dashboard
        if not spec.enabled:
            return
        dashboard = cloudwatch.Dashboard(
            self.service,
            "Dashboard",
            dashboard_name=self.d.name,
            default_interval=_range(spec.range),
        )
        for section in sorted(self.sections, key=lambda s: s.order):
            dashboard.add_widgets(_text(f"## {section.title}", height=1))
            for row in section.rows:
                dashboard.add_widgets(*row)
        self.dashboard = dashboard
        cdk.CfnOutput(
            self.service,
            "DashboardUrl",
            value=self.console("cloudwatch/home")
            + f"#dashboards/dashboard/{self.d.name}",
            description="CloudWatch dashboard of this deployment",
        )

    @property
    def titles(self) -> list[str]:
        return [s.title for s in sorted(self.sections, key=lambda s: s.order)]

    def _notify(self) -> None:
        emails = self.d.observability.alarms.email
        if not emails or not self.alarms:
            return
        topic = sns.Topic(
            self.service, "Alarms", display_name=f"n8n {self.d.name} alarms"
        )
        for email in emails:
            topic.add_subscription(subscriptions.EmailSubscription(email))
        action = cw_actions.SnsAction(topic)
        for alarm in self.alarms:
            alarm.add_alarm_action(action)
            alarm.add_ok_action(action)

    # ------------------------------------------------------------- sections

    def _header(self) -> None:
        d, plan, svc = self.d, self.plan, self.service
        # The console wants the literal name, double-encoded; the token would not do.
        log_group = quote(quote(f"/n8n-on-aws/{d.name}", safe=""), safe="")
        name = svc.cluster.cluster_name
        links = [f"[Open n8n]({svc.url})"]
        if d.runtime.platform == "eks":
            links.append(f"[EKS cluster]({self.console(f'eks/clusters/{name}')})")
        else:
            links += [
                f"[Logs]({self.console('cloudwatch/home')}"
                f"#logsV2:log-groups/log-group/{log_group.replace('%', '$')})",
                f"[ECS cluster]({self.console(f'ecs/v2/clusters/{name}/services')})",
            ]
        if self.data.db_construct is not None:
            links.append(f"[Database]({self.console('rds/home')}#databases:)")
        purpose = f" ({plan.purpose})" if plan.purpose else ""
        self.add(
            HEADER,
            f"n8n {d.name}",
            [
                [
                    _text(
                        f"**{plan.edition}** edition{purpose} · n8n `{d.n8n.version}`"
                        f" · {d.environment} · profile {d.profile} · {plan.platform}"
                        f" · topology {d.topology.mode}\n\n" + " · ".join(links)
                    )
                ]
            ],
        )

    def _health(self) -> None:
        d, svc = self.d, self.service
        rows: list[list[cloudwatch.IWidget]] = []
        if self.alarms:
            rows.append(
                [
                    cloudwatch.AlarmStatusWidget(
                        title="Alarms",
                        alarms=self.alarms,
                        width=WIDTH,
                        height=2 + (len(self.alarms) + 3) // 4,
                        sort_by=cloudwatch.AlarmStatusWidgetSortBy.STATE_UPDATED_TIMESTAMP,
                    )
                ]
            )
        insights = (
            d.observability.container_insights
            and d.runtime.ecs.cluster.kind == "create"
        )
        if d.runtime.platform == "eks":
            pass
        elif insights:
            specs = []
            for role in self.plan.roles:
                service = svc.services[role.name]
                dims = {
                    "ClusterName": svc.cluster.cluster_name,
                    "ServiceName": service.service_name,
                }
                specs.append(
                    (
                        f"{role.name} tasks (running / desired)",
                        [
                            cloudwatch.Metric(
                                namespace="ECS/ContainerInsights",
                                metric_name=name,
                                dimensions_map=dims,
                                statistic="Average",
                                label=label,
                            )
                            for name, label in (
                                ("RunningTaskCount", "running"),
                                ("DesiredTaskCount", "desired"),
                            )
                        ],
                    )
                )
            rows.append(self.graphs(specs, height=5))
        else:
            rows.append(
                [
                    _text(
                        "Task counts per role need Container Insights: set "
                        "`observability.container_insights: true` (billed per "
                        "metric and per GB of performance logs).",
                        height=1,
                    )
                ]
            )
        self.add(HEALTH, "Health", rows)

    def _ingress(self) -> None:
        svc = self.service
        distribution = svc.distribution
        if distribution is not None:
            dims = {"DistributionId": distribution.distribution_id, "Region": "Global"}

            def edge(name: str, statistic: str, label: str) -> cloudwatch.Metric:
                return cloudwatch.Metric(
                    namespace="AWS/CloudFront",
                    metric_name=name,
                    dimensions_map=dims,
                    statistic=statistic,
                    label=label,
                    region=EDGE_REGION,
                )

            self.add(
                INGRESS,
                "Ingress: CloudFront",
                [
                    self.graphs(
                        [
                            ("Requests", [edge("Requests", "Sum", "requests")]),
                            (
                                "Error rate (%)",
                                [
                                    edge("4xxErrorRate", "Average", "4xx"),
                                    edge("5xxErrorRate", "Average", "5xx"),
                                ],
                            ),
                            (
                                "Bytes downloaded",
                                [edge("BytesDownloaded", "Sum", "bytes")],
                            ),
                        ],
                        region=EDGE_REGION,
                    )
                ],
                covers=[distribution],
            )
        alb = svc.alb
        if alb is None:
            return
        target = elbv2.HttpCodeTarget
        health: list[cloudwatch.IMetric] = []
        for name, group in svc.target_groups.items():
            health.append(group.metrics.healthy_host_count(label=f"{name} healthy"))
            health.append(group.metrics.unhealthy_host_count(label=f"{name} unhealthy"))
        self.add(
            INGRESS,
            "Ingress: load balancer",
            [
                self.graphs(
                    [
                        (
                            "Requests",
                            [
                                alb.metrics.request_count(label="requests"),
                                alb.metrics.rejected_connection_count(
                                    label="rejected connections"
                                ),
                            ],
                        ),
                        (
                            "Errors",
                            [
                                alb.metrics.http_code_target(
                                    target.TARGET_4XX_COUNT, label="target 4xx"
                                ),
                                alb.metrics.http_code_target(
                                    target.TARGET_5XX_COUNT, label="target 5xx"
                                ),
                                alb.metrics.http_code_elb(
                                    elbv2.HttpCodeElb.ELB_5XX_COUNT, label="ALB 5xx"
                                ),
                            ],
                        ),
                        (
                            "Response time (s)",
                            [
                                alb.metrics.target_response_time(
                                    statistic="p50", label="p50"
                                ),
                                alb.metrics.target_response_time(
                                    statistic="p99", label="p99"
                                ),
                            ],
                        ),
                        ("Targets", health),
                    ]
                )
            ],
            covers=[alb],
        )
        self.alarm(
            "Errors5xx",
            alb.metrics.http_code_target(
                target.TARGET_5XX_COUNT, period=cdk.Duration.minutes(5)
            ),
            10,
            "n8n returned more than 10 errors in 5 minutes",
            evaluation_periods=1,
        )
        for name, group in svc.target_groups.items():
            self.alarm(
                f"{name.capitalize()}Unhealthy",
                group.metrics.unhealthy_host_count(
                    statistic="Maximum", period=cdk.Duration.minutes(5)
                ),
                0,
                f"an n8n {name} target has been unhealthy for 15 minutes",
            )

    def _firewall(self) -> None:
        """Allowed and blocked requests of each web ACL this deployment created."""
        svc = self.service
        if svc.edge_acl is not None:
            self._web_acl("CloudFront", "CLOUDFRONT", svc.edge_acl)
        if svc.alb_acl is not None:
            self._web_acl("ALB", "REGIONAL", svc.alb_acl)

    def _web_acl(self, title: str, kind: Scope, acl: wafv2.CfnWebACL) -> None:
        # CloudFront web ACLs report in us-east-1, without a Region dimension.
        region = EDGE_REGION if kind == "CLOUDFRONT" else None

        def waf(metric: str, rule: str, label: str) -> cloudwatch.Metric:
            dims = {"WebACL": str(acl.name), "Rule": rule}
            if kind == "REGIONAL":
                dims["Region"] = self.region
            return cloudwatch.Metric(
                namespace="AWS/WAFV2",
                metric_name=metric,
                dimensions_map=dims,
                statistic="Sum",
                label=label,
                region=region,
            )

        self.add(
            FIREWALL,
            f"Firewall: AWS WAF on {title}",
            [
                self.graphs(
                    [
                        (
                            "Requests allowed and blocked",
                            [
                                waf("AllowedRequests", "ALL", "allowed"),
                                waf("BlockedRequests", "ALL", "blocked"),
                            ],
                        ),
                        (
                            "Blocked by rule",
                            [
                                waf("BlockedRequests", rule, rule)
                                for rule in rule_names(self.d, kind)
                            ],
                        ),
                    ],
                    height=5,
                )
            ],
            covers=[acl],
        )

    def _login(self) -> None:
        """The Lambda@Edge login wall, seen from CloudFront and from its replicas.

        Lambda@Edge reports in the region of the regional edge cache that served each
        request, as ``us-east-1.<name>``, and rarely in the deployment's own region.
        The graphs read the cache regions of the deployment's continent. No alarm is
        created: a CloudWatch alarm cannot read metrics of another region.
        """
        svc = self.service
        function = svc.auth_function or (
            svc.edge.auth_function if svc.edge is not None else None
        )
        distribution = svc.distribution
        if function is None or distribution is None:
            return
        replica = f"us-east-1.{edge_auth_function_name(self.d)}"
        regions = edge_cache_regions(self.region)

        def edge(name: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/CloudFront",
                metric_name=name,
                dimensions_map={
                    "DistributionId": distribution.distribution_id,
                    "Region": "Global",
                },
                statistic="Sum",
                label=label,
                region=EDGE_REGION,
            )

        def replicas(name: str, statistic: str = "Sum") -> list[cloudwatch.IMetric]:
            return [
                cloudwatch.Metric(
                    namespace="AWS/Lambda",
                    metric_name=name,
                    dimensions_map={"FunctionName": replica},
                    statistic=statistic,
                    label=region,
                    region=region,
                )
                for region in regions
            ]

        self.add(
            LOGIN,
            "Login wall: Cognito at the edge",
            [
                [
                    _text(
                        f"Lambda@Edge `{replica}` runs on editor requests only; "
                        "webhook, form and MCP paths bypass it. It reports in the "
                        f"region of each regional edge cache ({', '.join(regions)} "
                        f"near {self.region}), with logs in `/aws/lambda/{replica}` "
                        "there.",
                        height=1,
                    )
                ],
                self.graphs(
                    [
                        (
                            "Function errors seen by CloudFront (from the first one)",
                            [
                                edge("LambdaExecutionError", "execution"),
                                edge("LambdaValidationError", "validation"),
                                edge("LambdaLimitExceededError", "limit exceeded"),
                            ],
                        ),
                        ("Invocations per region", replicas("Invocations")),
                        ("Errors per region", replicas("Errors")),
                        ("Duration p90 per region (ms)", replicas("Duration", "p90")),
                    ],
                    height=5,
                ),
            ],
            covers=[function],
        )

    def _jobs(self) -> None:
        """Jobs in the queue, from n8n's own metrics, next to the worker count."""
        d = self.d
        if not (d.is_queued and self.plan.metrics_agent):
            return
        worker = self.service.services["worker"]

        def m(name: str, label: str, statistic: str = "Maximum") -> cloudwatch.Metric:
            return n8n_metrics.metric(d, name, statistic=statistic, label=label)

        waiting = m("n8n_scaling_mode_queue_jobs_waiting", "waiting")
        workers = d.topology.workers
        note = (
            f"Workers scale out from 1 waiting job, faster from {workers.target}, "
            f"and in when the jobs in flight fit on one worker less for "
            f"{workers.scale_in_minutes} minutes."
            if d.scales_on_queue
            else f"Workers scale on CPU ({workers.target}%), not on these jobs."
        )
        self.add(
            JOBS,
            "Queue jobs",
            [
                [_text(note, height=1)],
                self.graphs(
                    [
                        (
                            "Jobs waiting and active",
                            [
                                waiting,
                                m("n8n_scaling_mode_queue_jobs_active", "active"),
                            ],
                        ),
                        (
                            "Jobs completed and failed",
                            [
                                m(
                                    "n8n_scaling_mode_queue_jobs_completed",
                                    "completed",
                                    "Sum",
                                ),
                                m(
                                    "n8n_scaling_mode_queue_jobs_failed",
                                    "failed",
                                    "Sum",
                                ),
                            ],
                        ),
                        (
                            "Running workers",
                            [
                                worker.metric_cpu_utilization(
                                    statistic="SampleCount", label="workers"
                                )
                            ],
                        ),
                    ],
                    period=cdk.Duration.minutes(1),
                ),
            ],
        )
        self.alarm(
            "QueueBacklog",
            waiting,
            workers.target,
            f"{workers.target} or more jobs have waited for 15 minutes: workers are "
            "at their maximum or cannot start",
            evaluation_periods=15,
            comparison=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        )

    def _process(self) -> None:
        """n8n's process metrics, when they are published to CloudWatch."""
        d = self.d
        if d.observability.prometheus != "cloudwatch":
            return

        def m(name: str, label: str) -> cloudwatch.Metric:
            return n8n_metrics.metric(d, name, label=label)

        self.add(
            PROCESS,
            "n8n process (main)",
            [
                self.graphs(
                    [
                        (
                            "Active workflows",
                            [m("n8n_active_workflow_count", "active workflows")],
                        ),
                        (
                            "Event loop lag p99 (s)",
                            [m("n8n_nodejs_eventloop_lag_p99_seconds", "lag p99")],
                        ),
                        (
                            "Memory (bytes)",
                            [
                                m("n8n_nodejs_heap_size_used_bytes", "heap used"),
                                m("n8n_process_resident_memory_bytes", "resident"),
                            ],
                        ),
                        ("Leader", [m("n8n_instance_role_leader", "leader")]),
                    ],
                    height=5,
                )
            ],
        )

    def _roles(self) -> None:
        d, svc = self.d, self.service
        rows: list[list[cloudwatch.IWidget]] = []
        services = []
        for role in self.plan.roles:
            service = svc.services[role.name]
            services.append(service)
            spot = role.name == "worker" and d.topology.workers.spot
            capacity = "Spot after 1 on-demand" if spot else d.runtime.ecs.capacity
            replicas = (
                f"{role.replicas_min}"
                if role.replicas_min == role.replicas_max
                else f"{role.replicas_min} to {role.replicas_max}"
            )
            rows.append(
                [
                    _text(
                        f"**{role.name}** · `{role.command}` · {replicas} tasks · "
                        f"{role.cpu} CPU units, {role.memory} MiB · {capacity} · "
                        f"scaling: {role.scaling}",
                        height=1,
                    )
                ]
            )
            rows.append(
                self.graphs(
                    [
                        (
                            f"{role.name} CPU (%)",
                            [
                                service.metric_cpu_utilization(label="average"),
                                service.metric_cpu_utilization(
                                    statistic="Maximum", label="maximum"
                                ),
                            ],
                        ),
                        (
                            f"{role.name} memory (%)",
                            [
                                service.metric_memory_utilization(label="average"),
                                service.metric_memory_utilization(
                                    statistic="Maximum", label="maximum"
                                ),
                            ],
                        ),
                    ],
                    height=5,
                    left_y_axis=cloudwatch.YAxisProps(min=0, max=100),
                )
            )
        self.add(ROLES, "n8n roles", rows, covers=services)
        main = svc.services["main"]
        self.alarm(
            "MainCpu",
            main.metric_cpu_utilization(period=cdk.Duration.minutes(5)),
            85,
            "n8n main CPU above 85% for 15 minutes",
        )
        if d.finops.schedule.kind != "office-hours":
            # ECS publishes service CPU every minute while a task runs: no sample
            # means no running main task.
            self.alarm(
                "MainDown",
                main.metric_cpu_utilization(
                    statistic="SampleCount", period=cdk.Duration.minutes(5)
                ),
                1,
                "no n8n main task has been running for 10 minutes",
                evaluation_periods=2,
                comparison=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
                missing=cloudwatch.TreatMissingData.BREACHING,
            )

    def _hosts(self) -> None:
        d, svc = self.d, self.service
        if d.runtime.platform != "ecs" or d.runtime.ecs.capacity != "ec2":
            return
        spec = d.runtime.ecs.ec2
        groups = svc.hosts

        def asg(name: str, kind: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/AutoScaling",
                metric_name=name,
                dimensions_map={
                    "AutoScalingGroupName": groups[kind].auto_scaling_group_name
                },
                statistic="Maximum",
                label=label,
            )

        def cluster(name: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/ECS",
                metric_name=name,
                dimensions_map={"ClusterName": svc.cluster.cluster_name},
                statistic="Maximum",
                label=label,
            )

        instances: list[cloudwatch.IMetric] = []
        leaving: list[cloudwatch.IMetric] = []
        for kind in groups:
            instances += [
                asg("GroupInServiceInstances", kind, f"{kind} in service"),
                asg("GroupDesiredCapacity", kind, f"{kind} desired"),
            ]
            leaving.append(asg("GroupTerminatingInstances", kind, f"{kind}"))
        spot = "spot" in groups
        types = ", ".join(spec.instance_types)
        summary = (
            f"**hosts** · {types} · on-demand {spec.min} to {spec.max}"
            + (f" · Spot 0 to {spec.spot_max} for workers" if spot else "")
            + " · ECS managed scaling and draining"
        )
        self.add(
            HOSTS,
            "ECS hosts (EC2 capacity)",
            [
                [_text(summary, height=1)],
                self.graphs(
                    [
                        ("Instances: in service and desired", instances),
                        (
                            "Cluster reservation (%)",
                            [
                                cluster("CPUReservation", "CPU reserved"),
                                cluster("MemoryReservation", "memory reserved"),
                            ],
                        ),
                        (
                            "Instances leaving"
                            + (" (Spot reclaims and scale-in)" if spot else ""),
                            leaving,
                        ),
                    ],
                    height=5,
                ),
            ],
            covers=list(groups.values()),
        )

    def _runners(self) -> None:
        d, svc = self.d, self.service
        if d.n8n.runners.mode != "external":
            return
        insights = (
            d.observability.container_insights
            and d.runtime.ecs.cluster.kind == "create"
        )
        if not insights:
            self.add(
                RUNNERS,
                "Task runners",
                [
                    [
                        _text(
                            "Runner sidecar CPU and memory need Container Insights: "
                            "set `observability.container_insights: true`.",
                            height=1,
                        )
                    ]
                ],
            )
            return

        def container(service_name: str, name: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="ECS/ContainerInsights",
                metric_name=name,
                dimensions_map={
                    "ClusterName": svc.cluster.cluster_name,
                    "ServiceName": service_name,
                    "ContainerName": "runners",
                },
                statistic="Average",
                label=label,
            )

        cpu, memory = [], []
        for role in self.plan.roles:
            name = svc.services[role.name].service_name
            cpu.append(container(name, "ContainerCpuUtilized", role.name))
            memory.append(container(name, "ContainerMemoryUtilized", role.name))
        self.add(
            RUNNERS,
            "Task runners",
            [
                self.graphs(
                    [
                        ("Runners CPU (units)", cpu),
                        ("Runners memory (MiB)", memory),
                    ],
                    height=5,
                )
            ],
        )

    def _controller_alb(self) -> None:
        """The ALB of the EKS release, found by name at deployment."""
        arn = self.kubernetes.load_balancer.arn
        # The metric dimension is the end of the ARN: app/<name>/<id>.
        dimension = cdk.Fn.join(
            "/",
            [
                cdk.Fn.select(1, cdk.Fn.split("/", arn)),
                cdk.Fn.select(2, cdk.Fn.split("/", arn)),
                cdk.Fn.select(3, cdk.Fn.split("/", arn)),
            ],
        )

        def alb(metric: str, statistic: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/ApplicationELB",
                metric_name=metric,
                dimensions_map={"LoadBalancer": dimension},
                statistic=statistic,
                label=label,
            )

        self.add(
            INGRESS,
            "Ingress: load balancer",
            [
                self.graphs(
                    [
                        ("Requests", [alb("RequestCount", "Sum", "requests")]),
                        (
                            "Errors",
                            [
                                alb("HTTPCode_ELB_5XX_Count", "Sum", "ALB 5xx"),
                                alb("HTTPCode_Target_5XX_Count", "Sum", "n8n 5xx"),
                            ],
                        ),
                        (
                            "Response time (s)",
                            [
                                alb("TargetResponseTime", "p50", "p50"),
                                alb("TargetResponseTime", "p99", "p99"),
                            ],
                        ),
                    ]
                )
            ],
        )

    def _kubernetes(self) -> None:
        """Pods and nodes of the cluster, from Container Insights."""
        d, svc = self.d, self.kubernetes
        name = svc.cluster.cluster_name
        namespace = d.runtime.eks.namespace
        covers: list[IConstruct] = [svc.created] if svc.created is not None else []
        covers += svc.nodes
        if not svc.insights:
            reason = (
                "set `observability.container_insights: true` to install it"
                if d.runtime.eks.cluster.kind == "create"
                else "enable it on the cluster, which this deployment does not own"
            )
            self.add(
                KUBERNETES,
                "Kubernetes",
                [[_text(f"Pod and node metrics need Container Insights: {reason}.")]],
                covers=covers,
            )
            return

        def pods(metric: str, label: str) -> cloudwatch.IMetric:
            query = (
                "{ContainerInsights,ClusterName,Namespace,PodName} "
                f'MetricName="{metric}" ClusterName="{name}" '
                f'Namespace="{namespace}"'
            )
            return cloudwatch.MathExpression(
                expression=f"SEARCH('{query}', 'Average', {self.period.to_seconds()})",
                label=label,
                period=self.period,
            )

        def cluster(metric: str, label: str, statistic: str = "Average") -> Any:
            return cloudwatch.Metric(
                namespace="ContainerInsights",
                metric_name=metric,
                dimensions_map={"ClusterName": name},
                statistic=statistic,
                label=label,
            )

        rows = [
            self.graphs(
                [
                    ("Pod CPU (% of the node)", [pods("pod_cpu_utilization", "")]),
                    (
                        "Pod memory (% of the node)",
                        [pods("pod_memory_utilization", "")],
                    ),
                    (
                        "Container restarts",
                        [pods("pod_number_of_container_restarts", "")],
                    ),
                ]
            ),
            self.graphs(
                [
                    ("Nodes", [cluster("cluster_node_count", "nodes")]),
                    (
                        "Node CPU and memory (%)",
                        [
                            cluster("node_cpu_utilization", "cpu"),
                            cluster("node_memory_utilization", "memory"),
                        ],
                    ),
                ]
            ),
        ]
        self.add(KUBERNETES, "Kubernetes", rows, covers=covers)

    def _logs(self) -> None:
        svc = self.service
        group = svc.logs
        # Migration names such as RemoveFailedExecutionStatus are not errors, and the
        # metrics agent prints its own config (and "error=<nil>") when it starts.
        errors = (
            r"filter @message like /(?i)(error|exception|failed)/"
            r" and @message not like /migration/"
            r" and @logStream not like /^metrics-agent\//"
        )
        self.add(
            LOGS,
            "Logs",
            [
                [
                    cloudwatch.LogQueryWidget(
                        title="Errors per role and container",
                        log_group_names=[group.log_group_name],
                        query_lines=[
                            'parse @logStream "*/*/*" as role, container, task',
                            errors,
                            "stats count(*) as errors by bin(5m), role",
                        ],
                        view=cloudwatch.LogQueryVisualizationType.LINE,
                        width=8,
                        height=6,
                    ),
                    cloudwatch.LogQueryWidget(
                        title="Latest errors",
                        log_group_names=[group.log_group_name],
                        query_lines=[
                            "fields @timestamp, @logStream, @message",
                            errors,
                            "sort @timestamp desc",
                            "limit 50",
                        ],
                        view=cloudwatch.LogQueryVisualizationType.TABLE,
                        width=16,
                        height=6,
                    ),
                ]
            ],
            covers=[group],
        )

    def _database(self) -> None:
        d = self.d
        spec = d.database
        if spec.kind == "sqlite":
            return
        if spec.kind == "external":
            self.add(
                DATABASE,
                "Database",
                [[_text(f"PostgreSQL at `{spec.host}` {_NOT_MONITORED}", height=1)]],
            )
            return
        db = self.data.db_construct
        if isinstance(db, rds.DatabaseCluster):
            first: list[tuple[str, Sequence[cloudwatch.IMetric]]] = []
            if spec.kind == "aurora-serverless":
                first.append(
                    (
                        "Capacity (ACU)",
                        [db.metric_serverless_database_capacity(label="ACU used")],
                    )
                )
            first += [
                ("CPU (%)", [db.metric_cpu_utilization(label="CPU")]),
                (
                    "Connections",
                    [db.metric_database_connections(label="connections")],
                ),
                (
                    "Freeable memory (bytes)",
                    [db.metric_freeable_memory(label="freeable")],
                ),
            ]
            rows = [
                self.graphs(first),
                self.graphs(
                    [
                        (
                            "Latency (s)",
                            [
                                db.metric("ReadLatency", label="read"),
                                db.metric("WriteLatency", label="write"),
                            ],
                        ),
                        ("Deadlocks", [db.metric_deadlocks(label="deadlocks")]),
                        (
                            "Volume used (bytes)",
                            [db.metric_volume_bytes_used(label="volume")],
                        ),
                    ]
                ),
            ]
            if spec.kind == "aurora-serverless":
                self.alarm(
                    "DatabaseAtMax",
                    db.metric_acu_utilization(period=cdk.Duration.minutes(5)),
                    90,
                    "Aurora has used more than 90% of max_acu for 15 minutes",
                )
            else:
                self.alarm(
                    "DatabaseCpu",
                    db.metric_cpu_utilization(period=cdk.Duration.minutes(5)),
                    85,
                    "database CPU above 85% for 15 minutes",
                )
            self.add(DATABASE, "Database: Aurora PostgreSQL", rows, covers=[db])
            return
        assert isinstance(db, rds.DatabaseInstance) and spec.kind == "rds"
        rows = [
            self.graphs(
                [
                    ("CPU (%)", [db.metric_cpu_utilization(label="CPU")]),
                    (
                        "Connections",
                        [db.metric_database_connections(label="connections")],
                    ),
                    (
                        "Free storage (bytes)",
                        [db.metric_free_storage_space(label="free")],
                    ),
                    (
                        "IOPS",
                        [
                            db.metric_read_iops(label="read"),
                            db.metric_write_iops(label="write"),
                        ],
                    ),
                ]
            )
        ]
        self.alarm(
            "DatabaseCpu",
            db.metric_cpu_utilization(period=cdk.Duration.minutes(5)),
            85,
            "database CPU above 85% for 15 minutes",
        )
        self.alarm(
            "DatabaseStorage",
            db.metric_free_storage_space(period=cdk.Duration.minutes(5)),
            spec.storage_gb * 1024**3 * 0.1,
            "less than 10% of the database storage is free",
            evaluation_periods=1,
            comparison=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
        )
        self.add(DATABASE, "Database: RDS PostgreSQL", rows, covers=[db])

    def _queue(self) -> None:
        d = self.d
        spec = d.queue
        if not d.is_queued or spec.kind == "none":
            return
        if spec.kind == "external":
            self.add(
                QUEUE,
                "Queue",
                [[_text(f"Redis at `{spec.host}` {_NOT_MONITORED}", height=1)]],
            )
            return
        queue = self.data.queue_construct
        assert queue is not None

        def cache(
            name: str, dims: dict[str, str], statistic: str, label: str
        ) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/ElastiCache",
                metric_name=name,
                dimensions_map=dims,
                statistic=statistic,
                label=label,
            )

        if spec.kind == "elasticache-serverless":
            dims = {"clusterId": self.data.queue_name}
            self.add(
                QUEUE,
                "Queue: ElastiCache Serverless",
                [
                    self.graphs(
                        [
                            (
                                "ECPUs",
                                [
                                    cache(
                                        "ElastiCacheProcessingUnits",
                                        dims,
                                        "Sum",
                                        "ECPUs",
                                    )
                                ],
                            ),
                            (
                                "Data stored (bytes)",
                                [cache("BytesUsedForCache", dims, "Average", "bytes")],
                            ),
                            (
                                "Connections",
                                [cache("CurrConnections", dims, "Average", "clients")],
                            ),
                            (
                                "Throttled commands",
                                [cache("ThrottledCmds", dims, "Sum", "throttled")],
                            ),
                        ]
                    )
                ],
                covers=[queue],
            )
            self.alarm(
                "QueueThrottled",
                cache("ThrottledCmds", dims, "Sum", "throttled").with_(
                    period=cdk.Duration.minutes(5)
                ),
                0,
                "the queue has throttled commands for 15 minutes",
            )
            return
        assert spec.kind == "elasticache"
        nodes = [
            f"{self.data.queue_name}-{index:03d}"
            for index in range(1, spec.replicas + 2)
        ]

        def per_node(name: str, statistic: str = "Average") -> list[cloudwatch.IMetric]:
            return [
                cache(name, {"CacheClusterId": node}, statistic, node) for node in nodes
            ]

        self.add(
            QUEUE,
            "Queue: ElastiCache",
            [
                self.graphs(
                    [
                        ("Engine CPU (%)", per_node("EngineCPUUtilization")),
                        ("Memory used (%)", per_node("DatabaseMemoryUsagePercentage")),
                        ("Connections", per_node("CurrConnections")),
                        ("Evictions", per_node("Evictions", "Sum")),
                    ]
                )
            ],
            covers=[queue],
        )
        memory = cloudwatch.MathExpression(
            expression="MAX([" + ",".join(f"m{i}" for i in range(len(nodes))) + "])",
            using_metrics={
                f"m{i}": metric
                for i, metric in enumerate(per_node("DatabaseMemoryUsagePercentage"))
            },
            period=cdk.Duration.minutes(5),
            label="memory used (%)",
        )
        self.alarm("QueueMemory", memory, 80, "queue memory above 80% for 15 minutes")

    def _files(self) -> None:
        fs = self.data.file_system
        if fs is None:
            return
        dims = {"FileSystemId": fs.file_system_id}

        def efs(
            name: str, statistic: str, label: str, **extra: str
        ) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/EFS",
                metric_name=name,
                dimensions_map={**dims, **extra},
                statistic=statistic,
                label=label,
            )

        self.add(
            FILES,
            "File system: EFS",
            [
                self.graphs(
                    [
                        (
                            "I/O limit used (%)",
                            [efs("PercentIOLimit", "Maximum", "I/O limit")],
                        ),
                        (
                            "Throughput (bytes)",
                            [
                                efs("DataReadIOBytes", "Sum", "read"),
                                efs("DataWriteIOBytes", "Sum", "write"),
                            ],
                        ),
                        (
                            "Client connections",
                            [efs("ClientConnections", "Sum", "clients")],
                        ),
                        (
                            "Storage (bytes)",
                            [
                                efs(
                                    "StorageBytes",
                                    "Average",
                                    "total",
                                    StorageClass="Total",
                                )
                            ],
                        ),
                    ]
                )
            ],
            covers=[fs],
        )
        self.alarm(
            "FilesIoLimit",
            efs("PercentIOLimit", "Maximum", "I/O limit").with_(
                period=cdk.Duration.minutes(5)
            ),
            90,
            "EFS is above 90% of its I/O limit for 15 minutes",
        )

    def _backups(self) -> None:
        plan = self.data.backup_plan
        if plan is None:
            return
        d = self.d
        vault = plan.backup_vault.backup_vault_name

        def jobs(name: str, vault_name: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/Backup",
                metric_name=name,
                dimensions_map={"BackupVaultName": vault_name},
                statistic="Sum",
                period=cdk.Duration.hours(1),
                label=label,
            )

        specs = [
            (
                "Backup jobs",
                [
                    jobs("NumberOfBackupJobsCompleted", vault, "completed"),
                    jobs("NumberOfBackupJobsFailed", vault, "failed"),
                ],
            )
        ]
        failed = [("NumberOfBackupJobsFailed", vault, "BackupJobsFailed")]
        text = (
            f"AWS Backup plan `{d.name}-backup`, daily at 03:00 UTC, kept "
            f"{d.backup.retention_days} days."
        )
        if self.data.backup_copy is not None:
            target = f"{d.name}-copy"
            region = self.data.backup_copy.region
            specs.append(
                (
                    f"Copy jobs to {region}",
                    [
                        jobs("NumberOfCopyJobsCompleted", target, "completed"),
                        jobs("NumberOfCopyJobsFailed", target, "failed"),
                    ],
                )
            )
            failed.append(("NumberOfCopyJobsFailed", target, "CopyJobsFailed"))
            text += (
                f" Copies go to vault `{target}` in {region}; the copy jobs report "
                "under that vault name."
            )
        self.add(
            BACKUPS,
            "Backups",
            [[_text(text, height=1)], self.graphs(specs, height=5)],
            covers=[plan],
        )
        for name, vault_name, alarm_id in failed:
            noun = "copy" if "Copy" in name else "backup"
            self.alarm(
                alarm_id,
                jobs(name, vault_name, "failed"),
                0,
                f"an AWS Backup {noun} job failed in the last hour",
                evaluation_periods=1,
            )

    def _storage(self) -> None:
        spec = self.d.storage.bucket
        if spec.kind == "none":
            return
        bucket = self.data.bucket
        assert bucket is not None
        name = spec.name if spec.kind == "existing" else bucket.bucket_name

        def s3(name_: str, storage: str, label: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="AWS/S3",
                metric_name=name_,
                dimensions_map={"BucketName": name, "StorageType": storage},
                statistic="Average",
                label=label,
                period=cdk.Duration.days(1),
            )

        self.add(
            STORAGE,
            "Storage: S3",
            [
                self.graphs(
                    [
                        (
                            "Bucket size (bytes, reported daily once objects exist)",
                            [s3("BucketSizeBytes", "StandardStorage", "size")],
                        ),
                        (
                            "Objects (reported daily once objects exist)",
                            [s3("NumberOfObjects", "AllStorageTypes", "objects")],
                        ),
                    ],
                    height=5,
                    period=cdk.Duration.days(1),
                    start="-P14D",
                )
            ],
            covers=[bucket] if spec.kind == "create" else [],
        )

    def _network(self) -> None:
        vpc_spec = self.d.network.vpc
        if vpc_spec.kind == "existing":
            self.add(
                NETWORK,
                "Network",
                [[_text(f"The NAT of VPC `{vpc_spec.id}` {_NOT_MONITORED}", height=1)]],
            )
            return
        vpc = self.network.vpc
        gateways = [c for c in vpc.node.find_all() if isinstance(c, ec2.CfnNatGateway)]
        instances = [c for c in vpc.node.find_all() if isinstance(c, ec2.CfnInstance)]
        if gateways:

            def nat(name: str, statistic: str = "Sum") -> list[cloudwatch.Metric]:
                return [
                    cloudwatch.Metric(
                        namespace="AWS/NATGateway",
                        metric_name=name,
                        dimensions_map={"NatGatewayId": gateway.ref},
                        statistic=statistic,
                        label=f"gateway {index + 1}",
                    )
                    for index, gateway in enumerate(gateways)
                ]

            self.add(
                NETWORK,
                "Network: NAT gateway",
                [
                    self.graphs(
                        [
                            ("Bytes out to the internet", nat("BytesOutToDestination")),
                            (
                                "Active connections",
                                nat("ActiveConnectionCount", "Maximum"),
                            ),
                            ("Port allocation errors", nat("ErrorPortAllocation")),
                            ("Dropped packets", nat("PacketsDropCount")),
                        ]
                    )
                ],
                covers=gateways,
            )
            for index, metric in enumerate(nat("ErrorPortAllocation")):
                self.alarm(
                    f"NatPorts{index + 1}",
                    metric.with_(period=cdk.Duration.minutes(5)),
                    0,
                    "the NAT gateway ran out of ports for 15 minutes",
                )
        if instances:

            def ec2_(name: str, statistic: str) -> list[cloudwatch.Metric]:
                return [
                    cloudwatch.Metric(
                        namespace="AWS/EC2",
                        metric_name=name,
                        dimensions_map={"InstanceId": instance.ref},
                        statistic=statistic,
                        label=f"NAT instance {index + 1}",
                    )
                    for index, instance in enumerate(instances)
                ]

            self.add(
                NETWORK,
                "Network: NAT instance",
                [
                    self.graphs(
                        [
                            ("CPU (%)", ec2_("CPUUtilization", "Average")),
                            ("Bytes out", ec2_("NetworkOut", "Sum")),
                            (
                                "Status check failed",
                                ec2_("StatusCheckFailed", "Maximum"),
                            ),
                        ]
                    )
                ],
                covers=instances,
            )
            for index, metric in enumerate(ec2_("StatusCheckFailed", "Maximum")):
                self.alarm(
                    f"NatInstance{index + 1}",
                    metric.with_(period=cdk.Duration.minutes(5)),
                    0,
                    "the NAT instance fails its status checks: tasks lose egress",
                    evaluation_periods=2,
                )

    def _glue(self) -> None:
        function = self.service.origin_function
        if function is None:
            return
        self.add(
            GLUE,
            "Origin updater",
            [
                self.graphs(
                    [
                        (
                            "Invocations and errors",
                            [
                                function.metric_invocations(label="invocations"),
                                function.metric_errors(label="errors"),
                            ],
                        ),
                        ("Duration (ms)", [function.metric_duration(label="duration")]),
                    ],
                    height=5,
                )
            ],
            covers=[function],
        )
        self.alarm(
            "OriginUpdaterErrors",
            function.metric_errors(period=cdk.Duration.minutes(5)),
            0,
            "the CloudFront origin may point at a stopped task",
            evaluation_periods=1,
        )

    def _cost(self) -> None:
        d = self.d
        tag = f"n8n-on-aws:deployment = {d.name}"
        parts = [
            "[Cost Explorer](https://us-east-1.console.aws.amazon.com/costmanagement/"
            f"home#/cost-explorer): filter on the cost allocation tag `{tag}`"
        ]
        if d.finops.budget.monthly_usd is not None:
            parts.append(
                f"[Budget `{d.name}-monthly`](https://us-east-1.console.aws.amazon.com"
                f"/billing/home#/budgets): {d.finops.budget.monthly_usd:g} USD a month"
            )
        if d.finops.anomaly_detection:
            parts.append(
                "[Cost anomalies](https://us-east-1.console.aws.amazon.com/"
                "costmanagement/home#/anomaly-detection/overview)"
            )
        self.add(COST, "Cost", [[_text(" · ".join(parts), height=1)]])


# Regions that host CloudFront's regional edge caches, by continent.
_EDGE_CACHES = {
    "eu": ("eu-central-1", "eu-west-1", "eu-west-2"),
    "us": ("us-east-1", "us-east-2", "us-west-1", "us-west-2"),
    "ca": ("us-east-1", "us-east-2", "us-west-2"),
    "sa": ("sa-east-1", "us-east-1"),
    "ap": (
        "ap-northeast-1",
        "ap-northeast-2",
        "ap-south-1",
        "ap-southeast-1",
        "ap-southeast-2",
    ),
}


def edge_cache_regions(region: str) -> tuple[str, ...]:
    """The regions where Lambda@Edge most likely reports for users near ``region``."""
    return _EDGE_CACHES.get(region.split("-")[0], ("eu-central-1", "ap-south-1"))


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def _resources(app: cdk.App) -> Iterator[cdk.CfnResource]:
    for stack in app.node.children:
        if isinstance(stack, cdk.Stack):
            for construct in stack.node.find_all():
                if isinstance(construct, cdk.CfnResource):
                    yield construct


def unmonitored(app: cdk.App, builder: DashboardBuilder) -> list[str]:
    """Paths of monitored-type resources that no dashboard section watches."""
    missing: list[str] = []
    for resource in _resources(app):
        if resource.cfn_resource_type not in MONITORED_TYPES:
            continue
        path = resource.node.path
        if any(marker in path for marker in FRAMEWORK_MARKERS):
            continue
        if not any(path == c or path.startswith(c + "/") for c in builder.covered):
            missing.append(f"{resource.cfn_resource_type} {path}")
    return missing
