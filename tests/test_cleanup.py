"""``destroy`` and ``cleanup`` against a stubbed AWS CLI (no AWS call)."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from n8n_on_aws import cli

from .conftest import FIXTURES, UNPROTECTED

ZONE = [
    "ingress.hosted_zone.kind=existing",
    "ingress.hosted_zone.id=ZABC123",
    "ingress.hosted_zone.name=example.com",
    "ingress.domain=n8n.example.com",
    "ingress.certificate.kind=create",
]


def _sets(*assignments: str) -> list[str]:
    return [x for a in assignments for x in ("--set", a)]


class Aws:
    """A stand-in for ``subprocess.run`` that records the AWS CLI calls."""

    def __init__(self, groups: list[str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.groups = groups or []

    def __call__(self, command: list[str], **_: Any) -> Any:
        self.calls.append(command)
        stdout = ""
        if "describe-regions" in command:
            stdout = "eu-west-3 us-east-1"
        elif "describe-log-groups" in command:
            prefix = command[command.index("--log-group-name-prefix") + 1]
            stdout = " ".join(g for g in self.groups if g.startswith(prefix))
        elif "list-resource-record-sets" in command:
            stdout = json.dumps(
                [
                    {
                        "Name": "_abc.n8n.example.com.",
                        "Type": "CNAME",
                        "TTL": 60,
                        "ResourceRecords": [{"Value": "_x.acm-validations.aws."}],
                    },
                    {
                        "Name": "www.n8n.example.com.",
                        "Type": "CNAME",
                        "TTL": 60,
                        "ResourceRecords": [{"Value": "other.example.net."}],
                    },
                ]
            )
        elif "describe-db-cluster-snapshots" in command:
            stdout = "n8n-team-data-snap-1 other-snap"
        return cli.subprocess.CompletedProcess(command, 0, stdout, "")

    def verbs(self) -> list[str]:
        return [" ".join(c[1:3]) for c in self.calls]

    def deleted_groups(self) -> list[str]:
        return [
            c[c.index("--log-group-name") + 1]
            for c in self.calls
            if "delete-log-group" in c
        ]


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Aws:
    stub = Aws()
    monkeypatch.setattr(cli.shutil, "which", lambda _: "/usr/bin/aws")
    monkeypatch.setattr(cli.subprocess, "run", stub)
    return stub


def test_destroy_stops_on_deletion_protection_with_a_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli.subprocess, "call", lambda c: calls.append(c) or 0)
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["destroy", "-f", path, "--yes"], io.StringIO()) == 1
    assert calls == []
    err = capsys.readouterr().err
    assert "environment: dev" in err and "n8n-team" in err


@pytest.mark.parametrize(
    "assignment", ["environment=dev", UNPROTECTED], ids=["dev", "unprotected"]
)
def test_destroy_runs_when_protection_is_off(
    monkeypatch: pytest.MonkeyPatch, assignment: str
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli.subprocess, "call", lambda c: calls.append(c) or 0)
    path = str(FIXTURES / "small-team.yaml")
    args = ["destroy", "-f", path, "--yes", *_sets(assignment)]
    assert cli.main(args, io.StringIO()) == 0
    assert len(calls) == 1


def test_cleanup_without_terminal_or_yes_fails_clearly(
    aws: Aws, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(
        "builtins.input", lambda *_: pytest.fail("input() must not be called")
    )
    out = io.StringIO()
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path], out) == cli.EXIT_USAGE
    assert "[y/N]" in out.getvalue()
    assert "add --yes" in capsys.readouterr().err
    assert aws.calls == []


def test_cleanup_asks_on_a_terminal(aws: Aws, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path], io.StringIO()) == 0
    assert aws.calls == []


def test_cleanup_deletes_provider_log_groups_in_every_region(aws: Aws) -> None:
    aws.groups = [
        "n8n-team-n8n-OriginUpdaterProviderLogsABC",
        "n8n-team-network-CloudFrontPrefixListLogsDEF",
        "/aws/lambda/n8n-team-network-CustomVpcRestrictDefaultSG-abc",
        "n8n-team-other-unrelated",
        "n8n-teammate-n8n-Logs",
    ]
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path, "--yes"], io.StringIO()) == 0
    deleted = aws.deleted_groups()
    for group in aws.groups[:3]:
        assert deleted.count(group) >= 2  # deployment region and us-east-1
    assert "n8n-teammate-n8n-Logs" not in deleted
    assert "n8n-team-other-unrelated" not in deleted


def test_cleanup_deletes_container_insights_groups_on_eks(aws: Aws) -> None:
    aws.groups = [
        f"/aws/containerinsights/n8n-eks/{kind}"
        for kind in ("application", "dataplane", "host", "performance")
    ]
    path = str(FIXTURES / "eks-new-cluster.yaml")
    out = io.StringIO()
    code = cli.main(["cleanup", "-f", path, "--yes", *_sets("name=n8n-eks")], out)
    assert code in (0, 1)
    assert set(aws.groups) <= set(aws.deleted_groups())


def test_cleanup_leaves_container_insights_groups_on_ecs(aws: Aws) -> None:
    aws.groups = ["/aws/containerinsights/n8n-team/application"]
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path, "--yes"], io.StringIO()) == 0
    assert not any("containerinsights" in g for g in aws.deleted_groups())


def test_cleanup_deletes_only_acm_validation_records(aws: Aws) -> None:
    path = str(FIXTURES / "small-team.yaml")
    args = ["cleanup", "-f", path, "--yes", *_sets(*ZONE)]
    assert cli.main(args, io.StringIO()) == 0
    changes = [c for c in aws.calls if "change-resource-record-sets" in c]
    assert len(changes) == 1
    batch = json.loads(changes[0][changes[0].index("--change-batch") + 1])
    record = batch["Changes"][0]["ResourceRecordSet"]
    assert batch["Changes"][0]["Action"] == "DELETE"
    assert record["Name"] == "_abc.n8n.example.com."


def test_cleanup_keeps_dns_records_of_an_existing_certificate(aws: Aws) -> None:
    path = str(FIXTURES / "small-team.yaml")
    zone = [z for z in ZONE if "certificate" not in z]
    zone.append("ingress.certificate.kind=none")
    args = ["cleanup", "-f", path, "--yes", *_sets(*zone)]
    assert cli.main(args, io.StringIO()) == 0
    assert not any("route53" in c for c in aws.calls)


def test_cleanup_keeps_secret_and_snapshots_without_purge(aws: Aws) -> None:
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path, "--yes"], io.StringIO()) == 0
    assert not any("delete-secret" in c or "rds" in c for c in aws.calls)


def test_purge_lists_then_deletes_secret_and_snapshots(aws: Aws) -> None:
    path = str(FIXTURES / "small-team.yaml")
    out = io.StringIO()
    assert cli.main(["cleanup", "-f", path, "--yes", "--purge"], out) == 0
    text = out.getvalue()
    assert "n8n-team/n8n-encryption-key" in text and "n8n-team-data-snap-1" in text
    assert "other-snap" not in text
    secret = next(c for c in aws.calls if "delete-secret" in c)
    assert "--force-delete-without-recovery" in secret
    snapshot = next(c for c in aws.calls if "delete-db-cluster-snapshot" in c)
    assert "n8n-team-data-snap-1" in snapshot


def test_purge_declined_deletes_nothing(
    aws: Aws, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    answers = iter(["y", "n"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["cleanup", "-f", path, "--purge"], io.StringIO()) == 0
    assert not any(
        "delete-secret" in c or "delete-db" in " ".join(c) for c in aws.calls
    )


def test_purge_removes_the_replica_before_the_secret(aws: Aws) -> None:
    path = str(FIXTURES / "backup-cross-region.yaml")
    assert cli.main(["cleanup", "-f", path, "--yes", "--purge"], io.StringIO()) == 0
    verbs = aws.verbs()
    assert verbs.index("secretsmanager remove-regions-from-replication") < verbs.index(
        "secretsmanager delete-secret"
    )


def test_destroy_notes_point_at_cleanup_and_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli.subprocess, "call", lambda command: 0)
    out = io.StringIO()
    path = str(FIXTURES / "small-team.yaml")
    assert cli.main(["destroy", "-f", path, "--yes", *_sets(UNPROTECTED)], out) == 0
    text = out.getvalue()
    assert "cleanup --purge" in text
    assert "delete it if the domain is gone" not in text
    assert "until `n8n-on-aws cleanup` deletes it" in text
