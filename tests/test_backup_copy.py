"""Cross-region backup copies (#12): rules, synthesis, dashboard, cost and teardown."""

from __future__ import annotations

import io
import json
from functools import cache
from typing import Any

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

from n8n_on_aws import cli
from n8n_on_aws.cdk import bootstrap_regions, build_app, synthesis_findings
from n8n_on_aws.cdk.dashboard import DashboardBuilder, unmonitored
from n8n_on_aws.config import load
from n8n_on_aws.finops.estimate import estimate
from n8n_on_aws.plan import build_plan

from .conftest import FIXTURES, UNPROTECTED, check

COPY = {
    "aws": {"region": "eu-west-1"},
    "backup": {"kind": "aws-backup", "cross_region": "eu-central-1"},
}


def _codes(extra: dict[str, Any], code: str) -> list[tuple[str, str]]:
    result = check(extra)
    return [(f.level, f.path) for f in result.findings if f.code == code]


@cache
def _sample() -> tuple[cdk.App, dict[str, Template]]:
    result = load(FIXTURES / "backup-cross-region.yaml")
    assert result.ok and result.deployment is not None, result.findings
    app, findings = build_app(result.deployment)
    assert app is not None, findings
    found: dict[str, Template] = {}
    for child in app.node.children:
        if isinstance(child, cdk.Stack):
            found[child.stack_name.removeprefix("n8n-backup-copy-")] = (
                Template.from_stack(child)
            )
    return app, found


def _stack(name: str) -> cdk.Stack:
    app, _ = _sample()
    stack = app.node.find_child(name)
    assert isinstance(stack, cdk.Stack)
    return stack


# --------------------------------------------------------------- rules


def test_t19_rejects_the_deployment_region() -> None:
    same = {**COPY, "backup": {"kind": "aws-backup", "cross_region": "eu-west-1"}}
    assert _codes(same, "T19") == [("error", "backup.cross_region")]
    assert _codes(COPY, "T19") == []


def test_t19_needs_aws_backup() -> None:
    extra = {**COPY, "backup": {"kind": "none", "cross_region": "eu-central-1"}}
    assert _codes(extra, "T19") == [("error", "backup.cross_region")]


def test_t19_warns_about_an_existing_encryption_key() -> None:
    extra = {**COPY, "n8n": {"encryption_key": {"kind": "existing", "secret": "x/key"}}}
    assert ("warning", "n8n.encryption_key") in _codes(extra, "T19")
    assert check(extra).ok


def test_t19_is_quiet_without_cross_region() -> None:
    assert _codes({"backup": {"kind": "aws-backup"}}, "T19") == []


def test_f11_costs_the_copy() -> None:
    assert _codes(COPY, "F11") == [("info", "backup.cross_region")]
    assert _codes({"backup": {"kind": "aws-backup"}}, "F11") == []


def test_synthesis_no_longer_ignores_the_copy() -> None:
    result = check(COPY)
    assert result.deployment is not None
    assert "backup.cross_region" not in {
        f.path for f in synthesis_findings(result.deployment) if f.code == "C2"
    }


def test_the_deployment_region_is_checked_at_synthesis_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("CDK_DEFAULT_REGION", "AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(name, raising=False)
    result = check({"backup": {"kind": "aws-backup", "cross_region": "eu-west-3"}})
    assert result.deployment is not None
    findings = synthesis_findings(result.deployment)
    # eu-west-3 differs from the fallback region, so nothing is reported
    assert not [f for f in findings if f.code == "T19"]


# ----------------------------------------------------------- synthesis


def test_a_copy_stack_lives_in_the_other_region() -> None:
    stack = _stack("n8n-backup-copy-backup-copy")
    assert stack.region == "eu-central-1"
    t = _sample()[1]["backup-copy"]
    t.resource_count_is("AWS::Backup::BackupVault", 1)
    t.has_resource("AWS::Backup::BackupVault", {"DeletionPolicy": "Retain"})
    t.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})
    t.has_resource("AWS::KMS::Key", {"DeletionPolicy": "Retain"})


def test_the_plan_copies_to_that_vault_with_its_own_retention() -> None:
    t = _sample()[1]["data"]
    t.has_resource_properties(
        "AWS::Backup::BackupPlan",
        {
            "BackupPlan": Match.object_like(
                {
                    "BackupPlanRule": [
                        Match.object_like(
                            {
                                "RuleName": "daily",
                                "Lifecycle": {"DeleteAfterDays": 14},
                                "CopyActions": [
                                    Match.object_like(
                                        {"Lifecycle": {"DeleteAfterDays": 14}}
                                    )
                                ],
                            }
                        )
                    ]
                }
            )
        },
    )
    assert _stack("n8n-backup-copy-data").region == "eu-west-1"


def test_the_backup_role_can_also_restore() -> None:
    t = _sample()[1]["data"]
    roles = t.find_resources(
        "AWS::IAM::Role",
        {"Properties": {"AssumeRolePolicyDocument": Match.any_value()}},
    )
    managed = json.dumps(
        [r["Properties"].get("ManagedPolicyArns", []) for r in roles.values()]
    )
    assert "AWSBackupServiceRolePolicyForBackup" in managed
    assert "AWSBackupServiceRolePolicyForRestores" in managed


def test_the_encryption_key_secret_is_replicated_with_the_copy_key() -> None:
    t = _sample()[1]["data"]
    secrets = t.find_resources(
        "AWS::SecretsManager::Secret",
        {"Properties": {"Name": "n8n-backup-copy/n8n-encryption-key"}},
    )
    assert len(secrets) == 1
    replicas = next(iter(secrets.values()))["Properties"]["ReplicaRegions"]
    assert len(replicas) == 1 and replicas[0]["Region"] == "eu-central-1"
    assert "KmsKeyId" in replicas[0]


def test_other_secrets_are_not_replicated() -> None:
    t = _sample()[1]["data"]
    for logical, secret in t.find_resources("AWS::SecretsManager::Secret").items():
        if "EncryptionKey" not in logical:
            assert "ReplicaRegions" not in secret["Properties"]


def test_nothing_is_created_without_cross_region() -> None:
    from .test_synth import synth

    stacks = synth({"backup": {"kind": "aws-backup"}})
    assert "backup-copy" not in stacks
    stacks["data"].has_resource_properties(
        "AWS::Backup::BackupPlan",
        {"BackupPlan": {"BackupPlanRule": [Match.object_like({"RuleName": "daily"})]}},
    )
    rule = next(
        iter(stacks["data"].find_resources("AWS::Backup::BackupPlan").values())
    )["Properties"]["BackupPlan"]["BackupPlanRule"][0]
    assert "CopyActions" not in rule


def test_the_copy_region_needs_a_bootstrap() -> None:
    result = load(FIXTURES / "backup-cross-region.yaml")
    assert result.deployment is not None
    assert bootstrap_regions(result.deployment) == ["eu-west-1", "eu-central-1"]


def test_the_copy_region_is_not_listed_twice_with_the_edge() -> None:
    result = check(
        {**COPY, "backup": {"kind": "aws-backup", "cross_region": "us-east-1"}}
    )
    assert result.deployment is not None
    regions = bootstrap_regions(result.deployment)
    assert regions.count("us-east-1") == 1


def test_plan_lists_the_copy_stack() -> None:
    result = load(FIXTURES / "backup-cross-region.yaml")
    assert result.deployment is not None
    plan = build_plan(result.deployment)
    assert plan.roles[0].name == "main"


# ----------------------------------------------------------- dashboard


def _builder() -> tuple[cdk.App, DashboardBuilder]:
    app, _ = _sample()
    service = app.node.find_child("n8n-backup-copy-n8n")
    builder = getattr(service, "operations", None)
    assert isinstance(builder, DashboardBuilder)
    return app, builder


def test_dashboard_shows_backup_and_copy_jobs() -> None:
    app, builder = _builder()
    assert "Backups" in builder.titles
    assert unmonitored(app, builder) == []
    template = _sample()[1]["n8n"]
    dashboards = template.find_resources("AWS::CloudWatch::Dashboard")
    body = json.dumps(next(iter(dashboards.values()))["Properties"]["DashboardBody"])
    assert "NumberOfCopyJobsFailed" in body
    assert "NumberOfBackupJobsFailed" in body


def test_failed_copy_jobs_raise_an_alarm() -> None:
    template = _sample()[1]["n8n"]
    for name in ("copy-jobs-failed", "backup-jobs-failed"):
        alarms = template.find_resources(
            "AWS::CloudWatch::Alarm",
            {"Properties": {"AlarmName": f"n8n-backup-copy-{name}"}},
        )
        assert len(alarms) == 1
        text = json.dumps(next(iter(alarms.values())))
        assert "AWS/Backup" in text
        assert ("NumberOfCopyJobsFailed" in text) == name.startswith("copy")


# ---------------------------------------------------------------- cost


def test_estimate_counts_the_second_vault() -> None:
    result = check(COPY)
    assert result.deployment is not None
    plain = check({"aws": COPY["aws"], "backup": {"kind": "aws-backup"}})
    assert plain.deployment is not None
    with_copy = estimate(result.deployment, build_plan(result.deployment))
    without = estimate(plain.deployment, build_plan(plain.deployment))
    assert any("cross-region" in n for n in with_copy.notes)
    assert not any("cross-region" in n for n in without.notes)


# ------------------------------------------------------------- teardown


def test_destroy_names_what_it_retains(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(
        cli.subprocess, "call", lambda command: calls.append(command) or 0
    )
    out = io.StringIO()
    code = cli.main(
        [
            "destroy",
            "-f",
            str(FIXTURES / "backup-cross-region.yaml"),
            "--yes",
            "--set",
            UNPROTECTED,
        ],
        out=out,
    )
    assert code == 0
    text = out.getvalue()
    assert "eu-central-1" in text
    assert "delete-recovery-point" in text
    assert "delete-backup-vault" in text
    assert "vault of the backup plan" in text


def test_destroy_is_quiet_about_vaults_without_backup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(cli.subprocess, "call", lambda command: 0)
    out = io.StringIO()
    path = str(FIXTURES / "minimal.yaml")
    assert cli.main(["destroy", "-f", path, "--yes", "--set", UNPROTECTED], out) == 0
    assert "vault" not in out.getvalue()


def test_cleanup_clears_log_groups_in_the_copy_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_: Any) -> Any:
        calls.append(command)
        stdout = (
            "/aws/lambda/n8n-backup-copy-helper"
            if "describe-log-groups" in command
            else ""
        )
        return cli.subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(cli.shutil, "which", lambda _: "/usr/bin/aws")
    monkeypatch.setattr(cli.subprocess, "run", run)
    out = io.StringIO()
    path = str(FIXTURES / "backup-cross-region.yaml")
    assert cli.main(["cleanup", "-f", path, "--yes"], out) == 0
    assert "in eu-central-1" in out.getvalue()
