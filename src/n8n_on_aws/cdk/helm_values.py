"""Values of the official n8n Helm chart, generated from the plan.

Pure: no CDK import, so the values can be rendered with ``helm template`` and checked
in tests. Values known only at deployment time are CDK tokens, resolved by the caller
through ``resolve``.

The chart owns the Kubernetes objects. The plan owns what n8n runs: the roles, their
sizes, their environment and their secrets. Settings that the chart derives from its
own values (database host, Redis host, execution mode) are given as values and not as
environment variables, so the two never disagree.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..config.models import Deployment, SecretRef
from ..plan import PUBLIC_PATHS, Plan, Role
from . import metrics as n8n_metrics

RELEASE = "n8n"
SERVICE_ACCOUNT = "n8n"
SECRET_NAME = "n8n-secrets"
RDS_CA_PATH = "/etc/ssl/rds/global-bundle.pem"
RDS_CA_URL = "https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"
INIT_IMAGE = "public.ecr.aws/amazonlinux/amazonlinux:2023"
# The chart serves these on the webhook processors when they are enabled.
CHART_WEBHOOK_PATHS = ["/webhook/", "/webhook-waiting/", "/form/", "/form-waiting/"]
CHART_WEBHOOK_PATHS += ["/mcp/"]
# Environment variables given to the chart as values, hence left out of the env lists.
STRUCTURAL_ENV = frozenset(
    {
        "DB_TYPE",
        "DB_POSTGRESDB_HOST",
        "DB_POSTGRESDB_PORT",
        "DB_POSTGRESDB_DATABASE",
        "DB_POSTGRESDB_SCHEMA",
        "DB_POSTGRESDB_SSL_ENABLED",
        "DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED",
        "EXECUTIONS_MODE",
        "OFFLOAD_MANUAL_EXECUTIONS_TO_WORKERS",
        "N8N_DISABLE_PRODUCTION_MAIN_PROCESS",
        "N8N_MULTI_MAIN_SETUP_ENABLED",
        "N8N_RUNNERS_MODE",
        "N8N_RUNNERS_MAX_CONCURRENCY",
        "QUEUE_BULL_REDIS_HOST",
        "QUEUE_BULL_REDIS_PORT",
        "QUEUE_BULL_REDIS_TLS",
        "QUEUE_BULL_REDIS_CLUSTER_NODES",
        "QUEUE_BULL_PREFIX",
        "QUEUE_HEALTH_CHECK_ACTIVE",
        "N8N_HOST",
        "N8N_PORT",
        "N8N_PROTOCOL",
        "N8N_EDITOR_BASE_URL",
        "N8N_WEBHOOK_URL",
        "TZ",
        "EXECUTIONS_TIMEOUT",
        "EXECUTIONS_DATA_PRUNE",
        "EXECUTIONS_DATA_MAX_AGE",
        "EXECUTIONS_DATA_PRUNE_MAX_COUNT",
        "EXECUTIONS_DATA_SAVE_ON_SUCCESS",
    }
)
# Secrets that the chart reads by itself, from values.
STRUCTURAL_SECRETS = frozenset(
    {
        "N8N_ENCRYPTION_KEY",
        "DB_POSTGRESDB_PASSWORD",
        "QUEUE_BULL_REDIS_PASSWORD",
        "N8N_RUNNERS_AUTH_TOKEN",
        "N8N_LICENSE_ACTIVATION_KEY",
    }
)
Resolve = Callable[[str], str]


def milli_cpu(units: int) -> str:
    """ECS-style CPU units (1024 = 1 vCPU) as Kubernetes millicores."""
    return f"{units * 1000 // 1024}m"


def _resources(role: Role) -> dict[str, Any]:
    return {
        "requests": {"cpu": milli_cpu(role.cpu), "memory": f"{role.memory}Mi"},
        "limits": {"memory": f"{role.memory}Mi"},
    }


def worker_concurrency(role: Role) -> int | None:
    for part in role.command.split():
        if part.startswith("--concurrency="):
            return int(part.split("=", 1)[1])
    return None


def secret_data(plan: Plan) -> dict[str, SecretRef]:
    """Every secret of the plan, by the environment variable that receives it."""
    main = next(role for role in plan.roles if role.name == "main")
    return dict(main.secrets)


def core_literals(plan: Plan) -> dict[str, str]:
    """Plain values that chart 1.21 also reads from the core secret."""
    main = next(role for role in plan.roles if role.name == "main")
    return {key: main.env[key] for key in ("N8N_HOST", "N8N_PORT", "N8N_PROTOCOL")}


def secret_keys(plan: Plan) -> set[str]:
    """Every key the synchronized secret holds."""
    return set(secret_data(plan)) | set(core_literals(plan))


def queue_prefix(plan: Plan) -> str:
    """Prefix of n8n's keys in Redis; BullMQ's default is ``bull``."""
    main = next(role for role in plan.roles if role.name == "main")
    return main.env.get("QUEUE_BULL_PREFIX", "bull")


def _secret_ref(name: str) -> dict[str, Any]:
    return {"secretKeyRef": {"name": SECRET_NAME, "key": name}}


def _env_list(
    env: dict[str, str],
    secrets: dict[str, SecretRef],
    resolve: Resolve,
    skip: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {"name": key, "value": resolve(value)}
        for key, value in sorted(env.items())
        if key not in STRUCTURAL_ENV
    ]
    items += [
        {"name": key, "valueFrom": _secret_ref(key)}
        for key in sorted(secrets)
        if key not in STRUCTURAL_SECRETS and key not in skip
    ]
    return items


def _role_only(role: Role, shared: dict[str, str]) -> dict[str, str]:
    """What a role sets beyond the variables every pod gets."""
    return {k: v for k, v in role.env.items() if shared.get(k) != v}


def behind_cloudfront(d: Deployment) -> bool:
    """True when CloudFront reaches the load balancer through a VPC origin."""
    return d.ingress.kind == "cloudfront"


def internet_facing(d: Deployment) -> bool:
    """The load balancer scheme, as on ECS: internal behind CloudFront."""
    return d.ingress.kind == "alb" and d.ingress.public


def load_balancer_name(d: Deployment) -> str:
    """A fixed name, so the stack can find the ALB that the controller creates."""
    return f"{d.name}-n8n"  # names have at most 25 characters, ALBs 32


def _ingress_annotations(
    d: Deployment,
    certificate_arn: str | None,
    prefix_list: str | None,
    waf_arn: str | None,
) -> dict[str, str]:
    ingress = d.ingress
    annotations = {
        "alb.ingress.kubernetes.io/scheme": (
            "internet-facing" if internet_facing(d) else "internal"
        ),
        "alb.ingress.kubernetes.io/load-balancer-name": load_balancer_name(d),
        "alb.ingress.kubernetes.io/target-type": "ip",
        "alb.ingress.kubernetes.io/group.name": RELEASE,
        "alb.ingress.kubernetes.io/healthcheck-path": "/healthz",
        "alb.ingress.kubernetes.io/load-balancer-attributes": (
            f"idle_timeout.timeout_seconds={ingress.idle_timeout_seconds},"
            "routing.http.drop_invalid_header_fields.enabled=true"
        ),
    }
    if behind_cloudfront(d):
        # Only CloudFront's origin-facing addresses reach the internal ALB.
        assert prefix_list is not None
        annotations["alb.ingress.kubernetes.io/security-group-prefix-lists"] = (
            prefix_list
        )
    else:
        annotations["alb.ingress.kubernetes.io/inbound-cidrs"] = ",".join(
            ingress.allowed_cidrs
        )
    if waf_arn:
        annotations["alb.ingress.kubernetes.io/wafv2-acl-arn"] = waf_arn
    if certificate_arn and not behind_cloudfront(d):
        annotations["alb.ingress.kubernetes.io/listen-ports"] = (
            '[{"HTTP": 80}, {"HTTPS": 443}]'
        )
        annotations["alb.ingress.kubernetes.io/ssl-redirect"] = "443"
        annotations["alb.ingress.kubernetes.io/certificate-arn"] = certificate_arn
    else:
        annotations["alb.ingress.kubernetes.io/listen-ports"] = '[{"HTTP": 80}]'
    return annotations


def login_annotations(d: Deployment, cognito: dict[str, str] | None) -> dict[str, str]:
    """ALB annotations that put the login wall on the editor paths."""
    mode = d.auth.mode
    if mode not in ("alb-cognito", "alb-oidc"):
        return {}
    prefix = "alb.ingress.kubernetes.io/"
    annotations = {
        f"{prefix}auth-on-unauthenticated-request": "authenticate",
        f"{prefix}auth-scope": "openid email",
        f"{prefix}auth-session-timeout": str(d.auth.session_hours * 3600),
        f"{prefix}auth-session-cookie": "AWSELBAuthSessionCookie",
    }
    if mode == "alb-cognito":
        assert cognito is not None
        annotations[f"{prefix}auth-type"] = "cognito"
        annotations[f"{prefix}auth-idp-cognito"] = json.dumps(
            {
                "userPoolARN": cognito["arn"],
                "userPoolClientID": cognito["client"],
                "userPoolDomain": cognito["domain"],
            },
            separators=(",", ":"),
        )
    else:
        oidc = d.auth.oidc
        assert oidc is not None
        annotations[f"{prefix}auth-type"] = "oidc"
        annotations[f"{prefix}auth-idp-oidc"] = json.dumps(
            {
                "issuer": oidc.issuer,
                "authorizationEndpoint": oidc.authorization_endpoint,
                "tokenEndpoint": oidc.token_endpoint,
                "userInfoEndpoint": oidc.user_info_endpoint,
                "secretName": OIDC_SECRET_NAME,
            },
            separators=(",", ":"),
        )
        annotations[f"{prefix}auth-scope"] = oidc.scope
    return annotations


OIDC_SECRET_NAME = "n8n-login"


def public_paths(d: Deployment, plan: Plan) -> list[str]:
    """Paths that skip the login wall, but the ones the chart already routes."""
    if d.auth.mode not in ("alb-cognito", "alb-oidc"):
        return []
    chart = (
        set(CHART_WEBHOOK_PATHS)
        if any(role.name == "webhook" for role in plan.roles)
        else set()
    )
    paths = []
    for path in PUBLIC_PATHS + d.auth.public_paths:
        base = path.removesuffix("*")
        if base in chart or base.rstrip("/") + "/" in chart:
            continue
        if path not in paths:
            paths.append(path)
    return paths


def _ingress_path(path: str, service: str) -> dict[str, Any]:
    """A path as the AWS Load Balancer Controller reads it: wildcards are kept."""
    return {
        "path": path,
        "pathType": "ImplementationSpecific" if "*" in path else "Exact",
        "backend": {"service": {"name": service, "port": {"number": 5678}}},
    }


def extra_ingresses(
    d: Deployment,
    plan: Plan,
    annotations: dict[str, str],
    ingress_class: str,
) -> list[dict[str, Any]]:
    """Ingresses the chart does not render: public paths and the hidden /metrics."""
    objects: list[dict[str, Any]] = []
    main = f"{RELEASE}-main"
    host = d.ingress.domain
    public = public_paths(d, plan)
    if public:
        objects.append(
            _ingress(
                "n8n-public",
                host,
                ingress_class,
                {**annotations, "alb.ingress.kubernetes.io/group.order": "20"},
                [_ingress_path(path, main) for path in public],
            )
        )
    if d.n8n.metrics or plan.metrics_agent:
        hide = "hide-metrics"
        hide_annotations = {
            **annotations,
            "alb.ingress.kubernetes.io/group.order": "10",
            f"alb.ingress.kubernetes.io/actions.{hide}": (
                '{"type":"fixed-response","fixedResponseConfig":{"contentType":'
                '"text/plain","statusCode":"404","messageBody":"Not Found"}}'
            ),
        }
        paths = [
            {
                "path": path,
                "pathType": pathtype,
                "backend": {
                    "service": {"name": hide, "port": {"name": "use-annotation"}}
                },
            }
            for path, pathtype in ((n8n_metrics.METRICS_PATH, "Prefix"),)
        ]
        objects.append(
            _ingress("n8n-hide-metrics", host, ingress_class, hide_annotations, paths)
        )
    return objects


def _ingress(
    name: str,
    host: str | None,
    ingress_class: str,
    annotations: dict[str, str],
    paths: list[dict[str, Any]],
) -> dict[str, Any]:
    rule: dict[str, Any] = {"http": {"paths": paths}}
    if host:
        rule["host"] = host
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "Ingress",
        "metadata": {"name": name, "annotations": annotations},
        "spec": {"ingressClassName": ingress_class, "rules": [rule]},
    }


def keda_objects(d: Deployment, plan: Plan) -> list[dict[str, Any]]:
    """The KEDA authentication object, when Redis needs a password."""
    queue = d.queue
    if getattr(queue, "auth", None) is None:
        return []
    return [
        {
            "apiVersion": "keda.sh/v1alpha1",
            "kind": "TriggerAuthentication",
            "metadata": {"name": "n8n-redis"},
            "spec": {
                "secretTargetRef": [
                    {
                        "parameter": "password",
                        "name": SECRET_NAME,
                        "key": "QUEUE_BULL_REDIS_PASSWORD",
                    }
                ]
            },
        }
    ]


def _worker_scaling(d: Deployment, plan: Plan, worker: Role) -> dict[str, Any]:
    """Workers: KEDA on the waiting jobs, or the chart's HPA on CPU."""
    workers = d.topology.workers
    if d.runtime.eks.keda == "none" or workers.scale_on == "cpu":
        return {
            "keda": {"enabled": False},
            "hpa": {
                "worker": {
                    "enabled": worker.replicas_max > worker.replicas_min,
                    "minReplicas": max(worker.replicas_min, 1),
                    "maxReplicas": worker.replicas_max,
                    "targetCPUUtilizationPercentage": workers.target
                    if workers.scale_on == "cpu"
                    else 70,
                }
            },
        }
    trigger: dict[str, Any] = {
        "type": "redis",
        "metadata": {
            "address": "",
            "listName": f"{queue_prefix(plan)}:jobs:wait",
            "listLength": str(workers.target),
            "enableTLS": "true" if _redis_tls(d) else "false",
        },
    }
    if getattr(d.queue, "auth", None) is not None:
        trigger["authenticationRef"] = {"name": "n8n-redis"}
    else:
        trigger.pop("authenticationRef", None)
    return {
        "hpa": {"worker": {"enabled": False}},
        "keda": {
            "enabled": True,
            "worker": {
                "minReplicaCount": worker.replicas_min,
                "maxReplicaCount": worker.replicas_max,
                "cooldownPeriod": workers.scale_in_minutes * 60,
                "triggers": [trigger],
            },
        },
    }


def _redis_tls(d: Deployment) -> bool:
    queue = d.queue
    return True if queue.kind != "external" else queue.tls


def chart_values(
    d: Deployment,
    plan: Plan,
    resolve: Resolve,
    *,
    ingress_class: str,
    certificate_arn: str | None = None,
    cognito: dict[str, str] | None = None,
    subnets: str | None = None,
    prefix_list: str | None = None,
    waf_arn: str | None = None,
) -> dict[str, Any]:
    """The values file of the release."""
    main = next(role for role in plan.roles if role.name == "main")
    webhook = next((r for r in plan.roles if r.name == "webhook"), None)
    worker = next((r for r in plan.roles if r.name == "worker"), None)
    mode = d.topology.mode
    queued = worker is not None
    shared = {k: v for k, v in main.env.items()}
    secrets = secret_data(plan)
    database = d.database
    assert database.kind != "sqlite"
    # Generated credentials always use the user "n8n", which the chart sets itself.
    managed_user = (
        frozenset()
        if database.kind == "external"
        else frozenset({"DB_POSTGRESDB_USER"})
    )

    values: dict[str, Any] = {
        "image": {"repository": d.n8n.image, "tag": d.n8n.version},
        "fullnameOverride": RELEASE,
        "queueMode": {"enabled": queued},
        "serviceAccount": {"create": True, "name": SERVICE_ACCOUNT},
        "config": {
            "timezone": d.n8n.timezone,
            "extraEnv": _env_list(shared, secrets, resolve, managed_user),
        },
        "secretRefs": {"existingSecret": SECRET_NAME},
        "resources": {"main": _resources(main)},
        "executions": {
            "timeout": d.n8n.executions.timeout_seconds,
            "data": {"saveOnSuccess": d.n8n.executions.save_on_success},
            "pruning": {
                "maxAge": d.n8n.executions.max_age_hours,
                "maxCount": d.n8n.executions.max_count,
            },
        },
    }

    # database
    env = main.env
    values["database"] = {
        "type": "postgresdb",
        "useExternal": True,
        "host": resolve(env["DB_POSTGRESDB_HOST"]),
        "port": int(env["DB_POSTGRESDB_PORT"]),
        "database": env["DB_POSTGRESDB_DATABASE"],
        "schema": env.get("DB_POSTGRESDB_SCHEMA", "public"),
        "user": "n8n",
        "passwordSecret": {"name": SECRET_NAME, "key": "DB_POSTGRESDB_PASSWORD"},
        "ssl": {"enabled": env.get("DB_POSTGRESDB_SSL_ENABLED") == "true"},
    }
    if values["database"]["ssl"]["enabled"]:
        reject = env.get("DB_POSTGRESDB_SSL_REJECT_UNAUTHORIZED") == "true"
        values["database"]["ssl"]["rejectUnauthorized"] = reject
    if "DB_POSTGRESDB_SSL_CA_FILE" in env:
        values.update(_rds_bundle())

    # queue
    if worker is not None:
        values["queueMode"].update(
            {
                "workerReplicaCount": worker.replicas_min,
                "workerConcurrency": worker_concurrency(worker),
                "workerExtraEnv": _env_list(_role_only(worker, shared), {}, resolve),
            }
        )
        redis: dict[str, Any] = {
            "enabled": True,
            "useExternal": True,
            "tls": _redis_tls(d),
        }
        if "QUEUE_BULL_REDIS_CLUSTER_NODES" in env:
            redis["clusterNodes"] = resolve(env["QUEUE_BULL_REDIS_CLUSTER_NODES"])
        else:
            redis["host"] = resolve(env["QUEUE_BULL_REDIS_HOST"])
            redis["port"] = int(env["QUEUE_BULL_REDIS_PORT"])
        if "QUEUE_BULL_PREFIX" in env:
            redis["prefix"] = env["QUEUE_BULL_PREFIX"]
        if "QUEUE_BULL_REDIS_PASSWORD" in secrets:
            redis["passwordSecret"] = {
                "name": SECRET_NAME,
                "key": "QUEUE_BULL_REDIS_PASSWORD",
            }
        values["redis"] = redis
        values["resources"]["worker"] = _resources(worker)
        values.update(_worker_scaling(d, plan, worker))

    # roles
    if webhook is not None:
        values["webhookProcessor"] = {
            "enabled": True,
            "replicaCount": webhook.replicas_min,
            "extraEnv": _env_list(_role_only(webhook, shared), {}, resolve),
        }
        values["resources"]["webhookProcessor"] = _resources(webhook)
        spec = d.topology.webhook
        values.setdefault("hpa", {})["webhookProcessor"] = {
            "enabled": webhook.replicas_max > webhook.replicas_min,
            "minReplicas": webhook.replicas_min,
            "maxReplicas": webhook.replicas_max,
            "targetCPUUtilizationPercentage": spec.scale_on_cpu,
        }
    if mode == "multi-main":
        values["multiMain"] = {
            "enabled": True,
            "replicas": main.replicas_min,
            "topologySpreadConstraints": {"enabled": True},
        }

    # licence
    key = secrets.get("N8N_LICENSE_ACTIVATION_KEY")
    values["license"] = {
        "enabled": key is not None,
        "existingSecret": {"name": SECRET_NAME, "key": "N8N_LICENSE_ACTIVATION_KEY"},
    }
    if key is None:
        values["license"].pop("existingSecret")

    # task runners
    if d.n8n.runners.mode == "external":
        values["taskRunners"] = {
            "enabled": True,
            "image": {"repository": d.n8n.runners.image, "tag": d.n8n.version},
            "authToken": {
                "existingSecret": SECRET_NAME,
                "existingSecretKey": "N8N_RUNNERS_AUTH_TOKEN",
            },
            "extraEnv": [
                {
                    "name": "N8N_RUNNERS_MAX_CONCURRENCY",
                    "value": str(d.n8n.runners.max_concurrency),
                }
            ],
        }
    else:
        values["taskRunners"] = {"enabled": False}

    # the address people use
    url = resolve(plan.url)
    values["editor"] = {"url": url.rstrip("/")}
    values["webhook"] = {"url": url.rstrip("/")}
    annotations = _ingress_annotations(d, certificate_arn, prefix_list, waf_arn)
    if subnets:
        annotations["alb.ingress.kubernetes.io/subnets"] = subnets
    wall = {**annotations, **login_annotations(d, cognito)}
    editor = {**wall, "alb.ingress.kubernetes.io/group.order": "100"}
    values["ingress"] = {
        "enabled": True,
        "className": ingress_class,
        "annotations": editor,
        "hosts": [
            {
                "host": d.ingress.domain,
                "paths": [{"path": "/", "pathType": "Prefix"}],
            }
        ],
    }
    if webhook is not None:
        values["ingress"]["webhookProcessor"] = {
            "enabled": True,
            "className": ingress_class,
            "annotations": {
                **annotations,
                "alb.ingress.kubernetes.io/group.order": "30",
            },
        }
    sticky = mode == "multi-main"
    service = {"alb.ingress.kubernetes.io/healthcheck-path": "/healthz"}
    if sticky:
        service["alb.ingress.kubernetes.io/target-group-attributes"] = (
            "stickiness.enabled=true,stickiness.type=lb_cookie,"
            "stickiness.lb_cookie.duration_seconds=3600"
        )
    values["service"] = {"main": {"annotations": service}}

    extra = extra_ingresses(d, plan, annotations, ingress_class)
    if worker is not None and values["keda"]["enabled"]:
        extra += keda_objects(d, plan)
    if extra:
        values["extraObjects"] = extra
    return values


def _rds_bundle() -> dict[str, Any]:
    """Download the RDS trust bundle before n8n starts, as the ECS task does."""
    return {
        "extraVolumes": [{"name": "rds-ca", "emptyDir": {}}],
        "extraVolumeMounts": [
            {"name": "rds-ca", "mountPath": "/etc/ssl/rds", "readOnly": True}
        ],
        "extraInitContainers": [
            {
                "name": "rds-ca",
                "image": INIT_IMAGE,
                "command": [
                    "sh",
                    "-c",
                    f"curl -fsSL {RDS_CA_URL} -o /certs/global-bundle.pem",
                ],
                "volumeMounts": [{"name": "rds-ca", "mountPath": "/certs"}],
            }
        ],
    }
