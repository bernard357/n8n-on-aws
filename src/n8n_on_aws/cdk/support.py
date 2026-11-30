"""What the CDK synthesis covers today, and what is deferred to later issues."""

from __future__ import annotations

from ..config.models import Deployment
from ..config.rules import Finding


def _not_yet(path: str, feature: str) -> Finding:
    return Finding(
        level="error",
        code="C1",
        path=path,
        message=f"{feature} is not synthesized yet",
        hint="see the roadmap in README.md; validate and plan already work",
    )


def _degraded(path: str, message: str) -> Finding:
    return Finding(level="warning", code="C2", path=path, message=message)


def _eks_findings(d: Deployment) -> list[Finding]:
    """What EKS does not cover yet."""
    findings: list[Finding] = []
    if d.finops.schedule.kind == "office-hours":
        findings.append(
            _degraded(
                "finops.schedule",
                "office hours are not applied on EKS; n8n runs around the clock",
            )
        )
    if d.runtime.eks.keda == "none" and d.is_queued:
        if d.topology.workers.scale_on == "queue-depth":
            findings.append(
                _degraded(
                    "runtime.eks.keda",
                    "without KEDA, workers scale on CPU instead of queue depth",
                )
            )
    if d.observability.prometheus == "cloudwatch":
        findings.append(
            _degraded(
                "observability.prometheus",
                "n8n metrics are not published to CloudWatch on EKS; ignored",
            )
        )
    if "workflow_role" in d.aws.model_fields_set and d.aws.workflow_role.kind != "none":
        findings.append(
            _not_yet(
                "aws.workflow_role",
                "the workflow role on EKS (n8n's system credentials do not "
                "handle Pod Identity)",
            )
        )
    return findings


def synthesis_findings(d: Deployment) -> list[Finding]:
    """Findings that only matter when the deployment is turned into stacks."""
    findings: list[Finding] = []
    if d.runtime.platform == "eks":
        findings.extend(_eks_findings(d))
    if d.backup.kind == "aws-backup" and d.backup.cross_region:
        from .app import environment

        region = environment(d).region
        if d.aws.region is None and d.backup.cross_region == region:
            findings.append(
                Finding(
                    level="error",
                    code="T19",
                    path="backup.cross_region",
                    message=f"{region} is the region of the deployment",
                    hint="pick another region",
                )
            )
    if d.observability.prometheus == "amp":
        findings.append(
            _degraded(
                "observability.prometheus",
                "Amazon Managed Service for Prometheus is not wired yet; ignored",
            )
        )
    if d.finops.anomaly_detection and not d.finops.budget.alert_emails:
        findings.append(
            _degraded(
                "finops.anomaly_detection",
                "anomaly detection needs finops.budget.alert_emails; skipped",
            )
        )
    if d.auth.mode == "cloudfront-cognito" and d.auth.cognito.kind == "existing":
        findings.append(
            Finding(
                level="info",
                code="C3",
                path="auth.cognito.client_id",
                message="the existing app client must have no secret, the code "
                f"grant, and https://{d.ingress.domain}/_auth/callback as a "
                "callback URL",
            )
        )
    if d.auth.mode == "alb-cognito" and d.auth.cognito.kind == "existing":
        findings.append(
            Finding(
                level="info",
                code="C3",
                path="auth.cognito.client_id",
                message="the existing app client must have a secret, the code "
                f"grant, and https://{d.ingress.domain}/oauth2/idpresponse as a "
                "callback URL",
            )
        )
    return findings
