from __future__ import annotations

import io
import json
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from n8n_on_aws.cli import main
from n8n_on_aws.config import set_override
from n8n_on_aws.config.profiles import PROFILES, apply_profile, deep_merge
from n8n_on_aws.plan import build_plan

from .conftest import BASE, FIXTURES, check, merge

ENTERPRISE = {
    "edition": "enterprise",
    "activation_key": {"secret": "n8n/license"},
}

# ---------------------------------------------------------------- profiles


def test_every_profile_resolves() -> None:
    for name in PROFILES:
        extra: dict[str, Any] = {"profile": name}
        if name == "xlarge":
            extra["n8n"] = {"license": ENTERPRISE}
        result = check(extra)
        assert result.ok, (name, result.findings)


def test_explicit_key_beats_profile() -> None:
    merged = apply_profile(merge(BASE, {"topology": {"main": {"cpu": 2048}}}))
    assert merged["topology"]["main"]["cpu"] == 2048
    assert merged["topology"]["main"]["memory"] == 2048  # from the small profile


def test_other_kind_replaces_profile_block() -> None:
    merged = deep_merge(
        {"database": {"kind": "aurora-serverless", "min_acu": 1}},
        {"database": {"kind": "rds"}},
    )
    assert merged["database"] == {"kind": "rds"}


def test_queue_topology_on_nano_gets_postgres() -> None:
    result = check({"profile": "nano", "topology": {"mode": "queue"}})
    assert result.deployment is not None
    assert result.deployment.database.kind == "aurora-serverless"
    assert result.deployment.queue.kind == "elasticache-serverless"


def test_dev_disables_deletion_protection() -> None:
    result = check({"environment": "dev"})
    assert result.deployment is not None
    assert result.deployment.database.kind == "aurora-serverless"
    assert result.deployment.database.deletion_protection is False


def test_set_override() -> None:
    data: dict[str, Any] = {}
    set_override(data, "topology.workers.max=12")
    set_override(data, "ingress.kind=alb")
    assert data == {"topology": {"workers": {"max": 12}}, "ingress": {"kind": "alb"}}


# -------------------------------------------------------------------- plan


def test_plan_split_routes_webhooks() -> None:
    result = check({"profile": "large"})
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    names = [role.name for role in plan.roles]
    assert names == ["main", "webhook", "worker"]
    main_env = plan.roles[0].env
    assert main_env["N8N_DISABLE_PRODUCTION_MAIN_PROCESS"] == "true"
    assert main_env["EXECUTIONS_MODE"] == "queue"
    assert plan.roles[2].env["QUEUE_HEALTH_CHECK_ACTIVE"] == "true"
    assert plan.roles[2].command == "n8n worker --concurrency=10"


def test_plan_secrets_never_inline() -> None:
    result = check(
        {
            "n8n": {"license": ENTERPRISE},
            "topology": {"mode": "multi-main"},
            "storage": {"bucket": {"kind": "create"}, "binary_data": "s3"},
        }
    )
    assert result.ok, result.findings
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    main = plan.roles[0]
    assert "N8N_LICENSE_ACTIVATION_KEY" in main.secrets
    assert "N8N_LICENSE_ACTIVATION_KEY" not in main.env
    assert main.env["N8N_MULTI_MAIN_SETUP_ENABLED"] == "true"
    assert main.env["N8N_EXTERNAL_STORAGE_S3_AUTH_AUTO_DETECT"] == "true"
    assert plan.tags["n8n-on-aws:edition"] == "enterprise"


def test_plan_sqlite_on_efs() -> None:
    result = check({"profile": "nano", "environment": "dev"})
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    assert plan.roles[0].env["DB_TYPE"] == "sqlite"
    assert plan.roles[0].env["N8N_DEFAULT_BINARY_DATA_MODE"] == "filesystem"
    assert plan.data_services["efs"] == "create"


def test_plan_user_env_override_is_reported() -> None:
    result = check({"n8n": {"env": {"N8N_LOG_LEVEL": "debug", "FOO": "bar"}}})
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    assert plan.roles[0].env["N8N_LOG_LEVEL"] == "debug"
    assert [f.code for f in plan.findings] == ["P1"]


def test_plan_public_paths_only_with_wall() -> None:
    open_plan = check()
    assert open_plan.deployment is not None
    assert build_plan(open_plan.deployment).public_paths == []
    walled = check({"auth": {"mode": "cloudfront-cognito"}})
    assert walled.deployment is not None
    assert "/webhook/*" in build_plan(walled.deployment).public_paths


def test_public_paths_cover_n8n_routes_without_session() -> None:
    # Routes n8n 2.48 serves to callers that carry no n8n session: webhooks,
    # forms, MCP (trigger and instance server with its OAuth endpoints), health,
    # signed binary-data links and the OAuth client metadata document.
    walled = check({"auth": {"mode": "cloudfront-cognito"}})
    assert walled.deployment is not None
    assert build_plan(walled.deployment).public_paths == [
        "/webhook/*",
        "/webhook-waiting/*",
        "/form/*",
        "/form-waiting/*",
        "/mcp/*",
        "/healthz*",
        "/mcp-server/*",
        "/mcp-oauth/*",
        "/.well-known/oauth-*",
        "/rest/binary-data/signed",
        "/rest/oauth2-credential/client-metadata.json",
    ]


def test_test_paths_and_oauth_callback_stay_behind_the_wall() -> None:
    walled = check({"auth": {"mode": "cloudfront-cognito"}})
    assert walled.deployment is not None
    public = build_plan(walled.deployment).public_paths
    for path in ("/webhook-test/*", "/form-test/*", "/mcp-test/*", "/rest/*"):
        assert path not in public


def test_binary_data_mode_is_explicit_without_deprecated_modes() -> None:
    # n8n 2.48 defaults to `filesystem` outside queue mode, which is lost with a
    # Fargate task, so the mode is always set; the modes list is deprecated.
    for extra in (
        {},
        {"storage": {"binary_data": "s3"}, "n8n": {"license": ENTERPRISE}},
    ):
        result = check(extra)
        assert result.deployment is not None
        env = build_plan(result.deployment).roles[0].env
        assert "N8N_DEFAULT_BINARY_DATA_MODE" in env
        assert "N8N_AVAILABLE_BINARY_DATA_MODES" not in env


# --------------------------------------------------------------------- cli


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out)
    return code, out.getvalue()


def test_cli_dry_run_minimal(tmp_path: Path) -> None:
    path = str(FIXTURES / "minimal.yaml")
    code, text = run("deploy", "-f", path, "--dry-run", "-o", str(tmp_path))
    assert code == 0
    assert "nothing was deployed" in text
    assert "n8n start" in text


def test_cli_validate_reports_errors(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("apiVersion: n8n-on-aws/v1\nname: bad\n", encoding="utf-8")
    code, text = run("validate", "-f", str(path))
    assert code == 1
    assert "L1" in text


def test_cli_set_overrides(tmp_path: Path) -> None:
    code, text = run(
        "validate",
        "-f",
        str(FIXTURES / "minimal.yaml"),
        "--set",
        "topology.mode=multi-main",
    )
    assert code == 1
    assert "multi-main setup needs the enterprise edition" in text


def test_cli_plan_json() -> None:
    code, text = run(
        "plan", "-f", str(FIXTURES / "queue-workers.yaml"), "--format", "json"
    )
    assert code == 0
    payload = json.loads(text)
    assert payload["valid"] is True
    assert [role["name"] for role in payload["plan"]["roles"]] == ["main", "worker"]


def test_cli_missing_file() -> None:
    code, _ = run("validate", "-f", "does-not-exist.yaml")
    assert code == 2


def test_cli_schema_matches_committed(tmp_path: Path) -> None:
    target = tmp_path / "schema.json"
    code, _ = run("schema", "-o", str(target))
    assert code == 0
    committed = FIXTURES.parent.parent / "schema" / "n8n-on-aws.v1.json"
    assert json.loads(target.read_text()) == json.loads(committed.read_text())


def test_plan_webhook_url_variable_follows_version() -> None:
    recent = check({"n8n": {"version": "2.48.5"}})
    assert recent.deployment is not None
    env = build_plan(recent.deployment).roles[0].env
    assert "N8N_WEBHOOK_URL" in env and "WEBHOOK_URL" not in env
    older = check({"n8n": {"version": "2.20.0"}})
    assert older.deployment is not None
    env = build_plan(older.deployment).roles[0].env
    assert "WEBHOOK_URL" in env and "N8N_WEBHOOK_URL" not in env


def test_serverless_queue_uses_a_plain_tls_client() -> None:
    # n8n's cluster client cannot reach ElastiCache Serverless over TLS.
    result = check({"topology": {"mode": "queue"}})
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    env = next(role for role in plan.roles if role.name == "worker").env
    assert env["QUEUE_BULL_REDIS_HOST"] == "${queue.endpoint}"
    assert env["QUEUE_BULL_REDIS_TLS"] == "true"
    assert env["QUEUE_BULL_PREFIX"] == "{n8n}"
    assert "QUEUE_BULL_REDIS_CLUSTER_NODES" not in env


# ---------------------------------------------------------- workflow role
def _plan_text(*arguments: str) -> str:
    out = io.StringIO()
    assert main(["plan", *arguments], out) == 0
    return out.getvalue()


def test_plan_prints_the_workflow_role_arn() -> None:
    text = _plan_text("-f", str(FIXTURES / "small-team.yaml"))
    assert "assume arn:aws:iam::${account}:role/n8n-team-workflows" in text
    assert "Add this statement" not in text


def test_plan_prints_the_trust_statement_of_an_existing_role() -> None:
    text = _plan_text("-f", str(FIXTURES / "existing-landing-zone.yaml"))
    arn = "arn:aws:iam::123456789012:role/platform-n8n-workflows"
    assert f"assume {arn}" in text
    assert f"Add this statement to the trust policy of {arn}" in text
    assert '"Action": "sts:AssumeRole"' in text and "TaskRoleArn" in text


def test_plan_prints_no_workflow_role_when_it_is_off() -> None:
    assert "workflows   :" not in _plan_text("-f", str(FIXTURES / "nano.yaml"))


class _Iam:
    """The AWS CLI as ``destroy`` sees the workflow role."""

    def __init__(self, attached: str, inline: str = "") -> None:
        self.attached, self.inline, self.calls = attached, inline, []

    def __call__(self, *arguments: str) -> Any:
        self.calls.append(list(arguments))
        stdout = ""
        if "list-attached-role-policies" in arguments:
            stdout = self.attached
        elif "list-role-policies" in arguments:
            stdout = self.inline
        return subprocess.CompletedProcess(list(arguments), 0, stdout, "")

    def verbs(self) -> list[str]:
        return [c[1] for c in self.calls]


BEDROCK = "arn:aws:iam::aws:policy/AmazonBedrockLimitedAccess"
CONSOLE = "arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess"


def _destroy(
    monkeypatch: pytest.MonkeyPatch, iam: _Iam, *arguments: str
) -> tuple[int, list[Any], io.StringIO]:
    from n8n_on_aws import cli

    cdk: list[Any] = []
    monkeypatch.setattr(cli, "_aws", iam)
    monkeypatch.setattr(cli.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(cli.subprocess, "call", lambda c: cdk.append(c) or 0)
    out = io.StringIO()
    path = str(FIXTURES / "small-team.yaml")
    code = main(
        [
            "destroy",
            "-f",
            path,
            "--set",
            "database.deletion_protection=false",
            *arguments,
        ],
        out,
    )
    return code, cdk, out


@pytest.mark.real_leftovers
def test_destroy_ignores_the_policies_the_stack_attached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    iam = _Iam(BEDROCK)
    code, cdk, _ = _destroy(monkeypatch, iam, "--yes")
    assert code == 0 and len(cdk) == 1
    assert "detach-role-policy" not in iam.verbs()


@pytest.mark.real_leftovers
def test_destroy_stops_with_a_hint_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    iam = _Iam(f"{BEDROCK}\t{CONSOLE}")
    code, cdk, out = _destroy(monkeypatch, iam)
    assert code == 1 and cdk == []
    assert CONSOLE in out.getvalue() and BEDROCK not in out.getvalue()
    assert "add --yes" in capsys.readouterr().err
    assert "detach-role-policy" not in iam.verbs()


@pytest.mark.real_leftovers
def test_destroy_stops_with_a_hint_when_declined(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    code, cdk, _ = _destroy(monkeypatch, _Iam(CONSOLE))
    assert code == 1 and cdk == []
    assert "n8n-team-workflows yourself" in capsys.readouterr().err


@pytest.mark.real_leftovers
def test_destroy_detaches_what_the_stack_did_not_attach_after_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    iam = _Iam(f"{BEDROCK} {CONSOLE}", "scratch")
    code, cdk, _ = _destroy(monkeypatch, iam, "--yes")
    assert code == 0 and len(cdk) == 1
    detached = [c for c in iam.calls if c[1] == "detach-role-policy"]
    assert [c[c.index("--policy-arn") + 1] for c in detached] == [CONSOLE]
    deleted = [c for c in iam.calls if c[1] == "delete-role-policy"]
    assert [c[c.index("--policy-name") + 1] for c in deleted] == ["scratch"]
    assert all("n8n-team-workflows" in c for c in detached + deleted)
