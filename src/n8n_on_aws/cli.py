"""The ``n8n-on-aws`` command line."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from .config import LoadResult, load
from .config.models import Deployment
from .config.rules import Finding
from .plan import Plan, build_plan, workflow_role_arn

if TYPE_CHECKING:
    from .finops.estimate import Estimate
    from .wizard.lookups import Runner

# Samples ship in the wheel as n8n_on_aws/samples; from source they are fixtures.
_PACKAGE = Path(__file__).parent
SAMPLES = (
    _PACKAGE / "samples"
    if (_PACKAGE / "samples").is_dir()
    else _PACKAGE.parents[1] / "fixtures" / "configuration"
)

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_USAGE = 2

_MARK = {"error": "✗", "warning": "!", "info": "·"}


def _print_findings(findings: list[Finding], out: TextIO) -> None:
    for f in findings:
        print(
            f"  {_MARK[f.level]} {f.level:<7} {f.code:<4} {f.path}: {f.message}",
            file=out,
        )
        if f.hint:
            print(f"                      → {f.hint}", file=out)


def _summary(path: str, result: LoadResult, out: TextIO) -> None:
    errors = sum(f.level == "error" for f in result.findings)
    warnings = sum(f.level == "warning" for f in result.findings)
    status = "valid" if result.ok else "invalid"
    print(f"{path}: {status} ({errors} errors, {warnings} warnings)", file=out)
    _print_findings(result.findings, out)


def _print_trust(d: Deployment, out: TextIO) -> None:
    """The statement to add to an existing workflow role, so that n8n may assume it."""
    if not d.has_workflow_role or d.aws.workflow_role.kind != "existing":
        return
    statement = {
        "Effect": "Allow",
        "Principal": {"AWS": "<TaskRoleArn, an output of the stack after deploy>"},
        "Action": "sts:AssumeRole",
    }
    print(
        f"\nAdd this statement to the trust policy of {d.aws.workflow_role.role_arn}:",
        file=out,
    )
    print(json.dumps(statement, indent=2), file=out)


def _print_plan(plan: Plan, show_env: bool, out: TextIO) -> None:
    print(
        f"\nDeployment {plan.name}  (profile {plan.profile}, {plan.environment})",
        file=out,
    )
    purpose = f", usage {plan.purpose}" if plan.purpose else ""
    print(f"  n8n edition : {plan.edition}{purpose}", file=out)
    print(f"  URL         : {plan.url}", file=out)
    print(f"  runtime     : {plan.platform}", file=out)
    print(f"  stacks      : {', '.join(plan.stacks)}", file=out)
    services = ", ".join(f"{k} {v}" for k, v in plan.data_services.items())
    print(f"  data        : {services}", file=out)
    if plan.public_paths:
        print(f"  open paths  : {' '.join(plan.public_paths)}", file=out)
    dashboard = f"dashboard {plan.name}" if plan.dashboard else "no dashboard"
    notify = (
        "alarms email " + ", ".join(plan.alarm_emails)
        if plan.alarm_emails
        else "alarms notify nobody"
    )
    print(f"  operations  : {dashboard}; {notify}", file=out)
    if plan.metrics_agent:
        print(
            "  n8n metrics : CloudWatch agent on main, namespace n8n-on-aws",
            file=out,
        )
    if plan.workflow_role:
        print(f"  workflows   : assume {plan.workflow_role}", file=out)
    print("  roles:", file=out)
    for role in plan.roles:
        replicas = (
            str(role.replicas_min)
            if role.replicas_min == role.replicas_max
            else f"{role.replicas_min}..{role.replicas_max}"
        )
        print(
            f"    - {role.name:<8} {role.command:<30} replicas {replicas:<6} "
            f"{role.cpu}cpu/{role.memory}MiB  scaling: {role.scaling}",
            file=out,
        )
        if show_env:
            for key, value in sorted(role.env.items()):
                print(f"        {key}={value}", file=out)
            for key, ref in sorted(role.secrets.items()):
                suffix = f":{ref.key}" if ref.key else ""
                print(f"        {key}=<secret {ref.secret}{suffix}>", file=out)
    if plan.findings:
        print("  plan notes:", file=out)
        _print_findings(plan.findings, out)


def _cost(d: Deployment, plan: Plan) -> Estimate:
    from .finops.estimate import estimate

    return estimate(d, plan)


def _print_cost(cost: Estimate, out: TextIO) -> None:
    where = cost.region if cost.priced_in == cost.region else f"{cost.region}*"
    print(
        f"\nMonthly cost estimate (USD, {where}, prices of {cost.prices_date})",
        file=out,
    )
    print(f"  {'component':<14} {'fixed':>9} {'usage':>9}", file=out)
    for component, (fixed, usage) in cost.by_component().items():
        print(f"  {component:<14} {fixed:>9.2f} {usage:>9.2f}", file=out)
    print(
        f"  {'total':<14} {cost.fixed:>9.2f} {cost.usage:>9.2f}"
        f"   = {cost.total:.2f} a month",
        file=out,
    )
    print("  lines:", file=out)
    for item in cost.items:
        if not (item.fixed or item.usage):
            continue
        note = f"  ({item.note})" if item.note else ""
        print(
            f"    {item.component:<13} {item.fixed + item.usage:>8.2f}  "
            f"{item.item}{note}",
            file=out,
        )
    assumed = ", ".join(f"{k} {v:g}" for k, v in cost.assumptions.items())
    print(f"  assumptions: {assumed} (finops.usage)", file=out)
    for note in cost.notes:
        print(f"  note: {note}", file=out)
    print(
        "  fixed: at the minimum size with no traffic; usage: from the assumptions. "
        "Taxes, support plans and credits are not included.",
        file=out,
    )


def _ceiling(d: Deployment, cost: Estimate) -> Finding | None:
    """An error when the estimate exceeds finops.max_monthly_usd."""
    ceiling = d.finops.max_monthly_usd
    if ceiling is None or cost.total <= ceiling:
        return None
    return Finding(
        level="error",
        code="F2",
        path="finops.max_monthly_usd",
        message=f"the estimate is {cost.total:.2f} USD a month "
        f"({cost.fixed:.2f} fixed), above the ceiling of {ceiling:g}",
        hint="see `plan --cost`; lower the sizes or raise the ceiling",
    )


def _capacity(d: Deployment, plan: Plan) -> Finding | None:
    """EC2 hosts against Fargate, at the minimum size of the same deployment."""
    if d.runtime.platform != "ecs" or d.runtime.ecs.capacity != "ec2":
        return None
    from .finops.estimate import compute_floor

    hosts, fargate = compute_floor(d, plan)
    cheaper = "below" if hosts < fargate else "above"
    return Finding(
        level="info",
        code="F9",
        path="runtime.ecs.capacity",
        message=f"EC2 hosts cost about {hosts:.0f} USD a month at the minimum, "
        f"{cheaper} Fargate for the same tasks ({fargate:.0f} USD), before "
        "Savings Plans or Reserved Instances",
        hint="EC2 pays off when the hosts are well packed and load is steady",
    )


def _load(args: argparse.Namespace, out: TextIO) -> LoadResult | None:
    path = Path(args.file)
    if not path.is_file():
        print(f"error: no such file: {path}", file=sys.stderr)
        return None
    try:
        return load(path, args.set)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None


def cmd_validate(args: argparse.Namespace, out: TextIO) -> int:
    result = _load(args, out)
    if result is None:
        return EXIT_USAGE
    _summary(args.file, result, out)
    return EXIT_OK if result.ok else EXIT_INVALID


def cmd_plan(args: argparse.Namespace, out: TextIO) -> int:
    result = _load(args, out)
    if result is None:
        return EXIT_USAGE
    want_cost = getattr(args, "cost", False)
    if args.format == "json":
        payload: dict[str, object] = {
            "valid": result.ok,
            "findings": [f.model_dump() for f in result.findings],
        }
        code = EXIT_OK if result.ok else EXIT_INVALID
        if result.ok and result.deployment is not None:
            plan = build_plan(result.deployment)
            payload["plan"] = plan.model_dump()
            cost = _cost(result.deployment, plan)
            if want_cost:
                payload["cost"] = cost.model_dump() | {
                    "fixed": cost.fixed,
                    "usage": cost.usage,
                    "total": cost.total,
                }
            note = _capacity(result.deployment, plan)
            if note is not None:
                payload["findings"].append(note.model_dump())  # type: ignore[attr-defined]
            over = _ceiling(result.deployment, cost)
            if over is not None:
                payload["valid"] = False
                payload["findings"].append(over.model_dump())  # type: ignore[attr-defined]
                code = EXIT_INVALID
        print(json.dumps(payload, indent=2), file=out)
        return code
    _summary(args.file, result, out)
    if not result.ok or result.deployment is None:
        return EXIT_INVALID
    plan = build_plan(result.deployment)
    _print_plan(plan, args.show_env, out)
    _print_trust(result.deployment, out)
    cost = _cost(result.deployment, plan)
    if want_cost:
        _print_cost(cost, out)
    else:
        print(
            f"\nEstimate: about {cost.total:.0f} USD a month "
            f"({cost.fixed:.0f} fixed); details with --cost",
            file=out,
        )
    note = _capacity(result.deployment, plan)
    if note is not None:
        _print_findings([note], out)
    over = _ceiling(result.deployment, cost)
    if over is not None:
        _print_findings([over], out)
        return EXIT_INVALID
    return EXIT_OK


def cmd_deploy(args: argparse.Namespace, out: TextIO) -> int:
    if not args.dry_run:
        return _run_cdk("deploy", args, out)
    args.format = "text"
    code = cmd_plan(args, out)
    if code != EXIT_OK:
        return code
    result = load(args.file, args.set)
    assert result.deployment is not None
    from .cdk import synthesize  # CDK starts a Node.js process: import lazily

    deployment = result.deployment
    outdir = Path(args.output or f"cdk.out/{deployment.name}")
    stacks, findings = synthesize(deployment, outdir)
    if findings:
        print("  synthesis notes:", file=out)
        _print_findings(findings, out)
    if any(f.level == "error" for f in findings):
        return EXIT_INVALID
    print("\nStacks:", file=out)
    for stack in stacks:
        total = sum(stack.resources.values())
        print(f"  - {stack.name} ({stack.region}): {total} resources", file=out)
        for kind, count in stack.resources.items():
            print(f"      {count:>3} {kind}", file=out)
        if stack.dashboard:
            print(f"      dashboard: {', '.join(stack.dashboard)}", file=out)
    print(
        f"\nDry run: templates written to {outdir}; nothing was deployed and "
        "no AWS API was called.",
        file=out,
    )
    return EXIT_OK


def cdk_command(verb: str, args: argparse.Namespace, name: str) -> list[str]:
    """The CDK CLI command line for ``verb`` (deploy, diff, destroy)."""
    app = [sys.executable, "-m", "n8n_on_aws.cdk", "-f", str(Path(args.file).resolve())]
    for assignment in args.set:
        app += ["--set", assignment]
    command = [
        "npx",
        "--yes",
        "aws-cdk@2",
        verb,
        "--all",
        "--app",
        shlex.join(app),
        "--output",
        f"cdk.out/{name}",
    ]
    if verb == "deploy":
        approval = "never" if args.yes else "broadening"
        command += ["--require-approval", approval]
    if verb == "destroy" and args.yes:
        command.append("--force")
    return command


def _run_cdk(verb: str, args: argparse.Namespace, out: TextIO) -> int:
    result = _load(args, out)
    if result is None:
        return EXIT_USAGE
    if not result.ok or result.deployment is None:
        _summary(args.file, result, out)
        return EXIT_INVALID
    from .cdk import synthesis_findings

    blocking = [f for f in synthesis_findings(result.deployment) if f.level == "error"]
    if verb == "deploy":
        over = _ceiling(
            result.deployment, _cost(result.deployment, build_plan(result.deployment))
        )
        if over is not None:
            blocking.append(over)
    if blocking:
        _print_findings(blocking, out)
        return EXIT_INVALID
    if verb == "destroy":
        hint = _protection_hint(result.deployment)
        if hint:
            print(hint, file=sys.stderr)
            return EXIT_INVALID
        if not _detach_leftovers(result.deployment, args, out):
            return EXIT_INVALID
    if shutil.which("npx") is None:
        print(
            "error: npx not found; install Node.js to run the CDK CLI", file=sys.stderr
        )
        return EXIT_USAGE
    command = cdk_command(verb, args, result.deployment.name)
    if verb == "deploy":
        from .cdk import bootstrap_regions

        regions = bootstrap_regions(result.deployment)
        print(
            "note: the CDK must be bootstrapped in "
            + ", ".join(regions)
            + " (npx aws-cdk@2 bootstrap aws://ACCOUNT/REGION)",
            file=out,
        )
    print("$ " + shlex.join(command), file=out)
    if verb == "destroy":
        print(
            "note: the encryption key secret is always retained; the database "
            "snapshot, the bucket and EFS are retained outside dev environments; "
            "the log groups of the stacks and of CDK's helper Lambdas stay too. "
            f"`n8n-on-aws cleanup -f {args.file}` deletes the log groups, and "
            "`cleanup --purge` also the secret and the snapshots (only if no "
            "backup needs the key)",
            file=out,
        )
        spec = result.deployment.backup
        if spec.kind == "aws-backup":
            print(
                "note: the vault of the backup plan stays when it holds recovery "
                "points; list it with aws backup list-backup-vaults, then delete its "
                "recovery points and the vault when you no longer need them",
                file=out,
            )
        if spec.kind == "aws-backup" and spec.cross_region:
            name = result.deployment.name
            print(
                f"note: the backup vault {name}-copy, its key and the replicated "
                f"encryption key secret stay in {spec.cross_region}, with the "
                "recovery points; remove them on purpose: aws backup "
                "list-recovery-points-by-backup-vault, aws backup "
                "delete-recovery-point for each, aws backup delete-backup-vault, "
                "then schedule the key for deletion; `cleanup --purge` deletes the "
                f"replicated secret {name}/n8n-encryption-key with the original",
                file=out,
            )
        if result.deployment.auth.mode == "cloudfront-cognito":
            print(
                "note: the Lambda@Edge login wall is retained, because AWS deletes "
                "its replicas hours after the distribution is gone; run "
                f"`n8n-on-aws cleanup -f {args.file}` a few hours later",
                file=out,
            )
        if result.deployment.ingress.certificate.kind == "create":
            print(
                "note: the certificate's DNS validation record (_<hash>.<domain> "
                "CNAME) stays in the hosted zone until `n8n-on-aws cleanup` "
                "deletes it",
                file=out,
            )
    out.flush()
    code = subprocess.call(command)
    if verb == "deploy" and code == 0:
        _print_workflow_role(result.deployment, out)
    return code


def _print_workflow_role(d: Deployment, out: TextIO) -> None:
    arn = workflow_role_arn(d)
    if arn is None:
        return
    print(f"\nWorkflow role: {arn}", file=out)
    print(
        "In n8n, create an AWS (Assume Role) credential, tick Use system "
        "credentials, and paste this ARN as the role ARN.",
        file=out,
    )
    _print_trust(d, out)
    out.flush()


def cmd_diff(args: argparse.Namespace, out: TextIO) -> int:
    return _run_cdk("diff", args, out)


def cmd_destroy(args: argparse.Namespace, out: TextIO) -> int:
    return _run_cdk("destroy", args, out)


def _aws(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["aws", *arguments], capture_output=True, text=True, check=False
    )


_MANAGED_DATABASES = ("aurora-serverless", "aurora", "rds")


def _protection_hint(d: Deployment) -> str | None:
    """Why ``destroy`` would stop on the database, or None when it will not."""
    spec = d.database
    if spec.kind not in _MANAGED_DATABASES:
        return None
    if d.environment == "dev" or not spec.deletion_protection:  # type: ignore[union-attr]
        return None
    return (
        f"error: the database of {d.name} has deletion protection, so the data "
        "stack cannot be deleted. Set `environment: dev` or "
        "`database.deletion_protection: false`, run `deploy` again, then "
        "`destroy`. Protection is not disabled for you, because it exists to "
        "stop this."
    )


def _confirmed(question: str, args: argparse.Namespace, out: TextIO) -> bool | None:
    """True when approved, False when declined, None without a way to ask."""
    if args.yes:
        return True
    print(question, end="", file=out)
    out.flush()
    if not sys.stdin.isatty():
        print("", file=out)
        print(
            "error: no terminal to answer the question; add --yes to approve",
            file=sys.stderr,
        )
        return None
    return input().strip().lower() in ("y", "yes")


def _words(run: subprocess.CompletedProcess[str]) -> list[str]:
    if run.returncode != 0:
        return []
    return [w for w in run.stdout.split() if w != "None"]


def _workflow_role_leftovers(d: Deployment) -> tuple[str, list[str], list[str]]:
    """Policies attached outside the stack to the workflow role: managed, inline."""
    spec = d.aws.workflow_role
    if spec.kind != "create" or shutil.which("aws") is None:
        return "", [], []
    role = f"{d.name}-workflows"
    attached = _words(
        _aws(
            "iam",
            "list-attached-role-policies",
            "--role-name",
            role,
            "--query",
            "AttachedPolicies[].PolicyArn",
            "--output",
            "text",
        )
    )
    inline = _words(
        _aws(
            "iam",
            "list-role-policies",
            "--role-name",
            role,
            "--query",
            "PolicyNames",
            "--output",
            "text",
        )
    )
    return role, [a for a in attached if a not in spec.managed_policies], inline


def _detach_leftovers(d: Deployment, args: argparse.Namespace, out: TextIO) -> bool:
    """Detach what was added to the workflow role outside the stack, once approved.

    CloudFormation cannot delete a role that still carries such policies. Returns
    False when ``destroy`` must stop.
    """
    role, attached, inline = _workflow_role_leftovers(d)
    if not attached and not inline:
        return True
    print(
        f"The role {role} carries policies that the stack did not attach, and "
        "CloudFormation cannot delete it with them:",
        file=out,
    )
    for name in [*attached, *inline]:
        print(f"  {name}", file=out)
    answer = _confirmed("Detach them and destroy? [y/N] ", args, out)
    if not answer:
        print(
            f"hint: detach them from {role} yourself, or run destroy again and "
            "answer y (or add --yes). Managed policies are only detached; inline "
            "policies are deleted",
            file=sys.stderr,
        )
        return False
    for arn in attached:
        _aws("iam", "detach-role-policy", "--role-name", role, "--policy-arn", arn)
    for name in inline:
        _aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", name)
    return True


def _stack_prefixes(d: Deployment) -> list[str]:
    """Log group prefixes of the stacks and of CDK's helper functions."""
    prefixes = [f"/aws/lambda/{d.name}-"]
    for stack in build_plan(d).stacks:
        prefixes += [f"{stack}-", f"/aws/lambda/{stack}-"]
    if d.runtime.platform == "eks":
        prefixes.append(f"/aws/containerinsights/{d.name}/")
    return list(dict.fromkeys(prefixes))


def _delete_log_groups(d: Deployment, regions: list[str], out: TextIO) -> None:
    for where in dict.fromkeys(regions):
        groups: dict[str, None] = {}
        for prefix in _stack_prefixes(d):
            listed = _aws(
                "logs",
                "describe-log-groups",
                "--region",
                where,
                "--log-group-name-prefix",
                prefix,
                "--query",
                "logGroups[].logGroupName",
                "--output",
                "text",
            )
            groups.update(dict.fromkeys(listed.stdout.split()))
        for group in groups:
            if (
                _aws(
                    "logs",
                    "delete-log-group",
                    "--region",
                    where,
                    "--log-group-name",
                    group,
                ).returncode
                == 0
            ):
                print(f"deleted log group {group} in {where}", file=out)


def _zone_id(d: Deployment) -> str | None:
    zone = d.ingress.hosted_zone
    if zone.kind == "existing":
        return zone.id
    if zone.kind != "lookup":
        return None
    found = _aws(
        "route53",
        "list-hosted-zones-by-name",
        "--dns-name",
        zone.name,
        "--max-items",
        "1",
        "--query",
        "HostedZones[?Name=='" + zone.name.rstrip(".") + ".'].Id",
        "--output",
        "text",
    )
    ident = found.stdout.strip().rsplit("/", 1)[-1]
    return ident or None


def _validation_records(d: Deployment, zone: str) -> list[dict[str, object]]:
    listed = _aws(
        "route53",
        "list-resource-record-sets",
        "--hosted-zone-id",
        zone,
        "--query",
        "ResourceRecordSets[?Type=='CNAME']",
        "--output",
        "json",
    )
    try:
        records = json.loads(listed.stdout or "[]")
    except ValueError:
        return []
    suffix = f"{d.ingress.domain}."
    return [
        r
        for r in records
        if str(r.get("Name", "")).endswith(suffix)
        and any(
            str(v.get("Value", "")).endswith("acm-validations.aws.")
            for v in r.get("ResourceRecords", [])
        )
    ]


def _delete_validation_records(d: Deployment, out: TextIO) -> None:
    """Delete the CNAMEs that validated a certificate the tool created."""
    if d.ingress.certificate.kind != "create" or not d.ingress.domain:
        return
    zone = _zone_id(d)
    if zone is None:
        return
    for record in _validation_records(d, zone):
        batch = {"Changes": [{"Action": "DELETE", "ResourceRecordSet": record}]}
        done = _aws(
            "route53",
            "change-resource-record-sets",
            "--hosted-zone-id",
            zone,
            "--change-batch",
            json.dumps(batch),
        )
        if done.returncode == 0:
            print(f"deleted DNS record {record['Name']}", file=out)
        else:
            print(f"error: {done.stderr.strip()}", file=sys.stderr)


def _snapshots(d: Deployment, region: str) -> list[tuple[str, str]]:
    """(kind, identifier) of the manual snapshots of the data stack."""
    prefix = f"{d.name}-data-".lower()
    found: list[tuple[str, str]] = []
    for kind, verb, key in (
        ("cluster", "describe-db-cluster-snapshots", "DBClusterSnapshots"),
        ("instance", "describe-db-snapshots", "DBSnapshots"),
    ):
        listed = _aws(
            "rds",
            verb,
            "--region",
            region,
            "--snapshot-type",
            "manual",
            "--query",
            f"{key}[].{key[:-1]}Identifier",
            "--output",
            "text",
        )
        found += [(kind, i) for i in listed.stdout.split() if i.startswith(prefix)]
    return found


def _purge(d: Deployment, region: str, args: argparse.Namespace, out: TextIO) -> int:
    """Delete the retained encryption key secret and database snapshots."""
    secret = f"{d.name}/n8n-encryption-key"
    secrets = d.n8n.encryption_key.kind != "existing"
    copy = d.backup.cross_region if d.backup.kind == "aws-backup" else None
    snapshots = _snapshots(d, region) if d.database.kind in _MANAGED_DATABASES else []
    if not secrets and not snapshots:
        print("nothing to purge", file=out)
        return EXIT_OK
    print("Purge deletes, with no way back:", file=out)
    if secrets:
        where = f", and its replica in {copy}" if copy else ""
        print(f"  - secret {secret} in {region}{where}", file=out)
    for _, ident in snapshots:
        print(f"  - database snapshot {ident} in {region}", file=out)
    print(
        "Without the encryption key, backups and exports cannot be read again.",
        file=out,
    )
    answer = _confirmed("Purge these? [y/N] ", args, out)
    if answer is None:
        return EXIT_USAGE
    if not answer:
        return EXIT_OK
    code = EXIT_OK
    if secrets:
        if copy:
            _aws(
                "secretsmanager",
                "remove-regions-from-replication",
                "--region",
                region,
                "--secret-id",
                secret,
                "--remove-replica-regions",
                copy,
            )
        done = _aws(
            "secretsmanager",
            "delete-secret",
            "--region",
            region,
            "--secret-id",
            secret,
            "--force-delete-without-recovery",
        )
        if done.returncode == 0:
            print(f"deleted secret {secret}", file=out)
        elif "ResourceNotFoundException" in done.stderr:
            print(f"secret {secret} is already gone", file=out)
        else:
            print(f"error: {done.stderr.strip()}", file=sys.stderr)
            code = EXIT_INVALID
    for kind, ident in snapshots:
        verb, option = (
            ("delete-db-cluster-snapshot", "--db-cluster-snapshot-identifier")
            if kind == "cluster"
            else ("delete-db-snapshot", "--db-snapshot-identifier")
        )
        done = _aws("rds", verb, "--region", region, option, ident)
        if done.returncode == 0:
            print(f"deleted snapshot {ident}", file=out)
        else:
            print(f"error: {done.stderr.strip()}", file=sys.stderr)
            code = EXIT_INVALID
    return code


def cmd_cleanup(args: argparse.Namespace, out: TextIO) -> int:
    """Delete what outlives ``destroy``.

    That is the log groups of the stacks and of CDK's helper functions (in the
    deployment region, in us-east-1 and in the backup copy region, plus the
    Container Insights groups on EKS), the DNS validation record of a certificate
    the tool created, and the Lambda@Edge login wall once AWS has removed its
    replicas. ``--purge`` also deletes the retained secret and snapshots.
    """
    result = _load(args, out)
    if result is None or result.deployment is None:
        if result is not None:
            _summary(args.file, result, out)
        return EXIT_USAGE if result is None else EXIT_INVALID
    from .cdk import environment
    from .cdk.edge import EDGE_REGION, edge_auth_function_name, needs_edge_auth

    d = result.deployment
    if shutil.which("aws") is None:
        print("error: the AWS CLI is needed for cleanup", file=sys.stderr)
        return EXIT_USAGE
    edge = needs_edge_auth(d)
    name = edge_auth_function_name(d)
    what = [f"the log groups of {d.name} left by CDK helpers and add-ons"]
    if edge:
        what.append(f"the Lambda@Edge function {name} (us-east-1)")
    if d.ingress.certificate.kind == "create":
        what.append("the certificate's DNS validation record")
    answer = _confirmed(f"Delete {', '.join(what)}? [y/N] ", args, out)
    if answer is None:
        return EXIT_USAGE
    if not answer:
        return EXIT_OK
    code = EXIT_OK
    region = environment(d).region or EDGE_REGION
    log_regions = [region, EDGE_REGION]
    if d.backup.kind == "aws-backup" and d.backup.cross_region:
        log_regions.append(d.backup.cross_region)
    _delete_validation_records(d, out)
    _delete_log_groups(d, log_regions, out)
    if args.purge:
        code = _purge(d, region, args, out)
    if not edge:
        return code
    deleted = _aws(
        "lambda", "delete-function", "--region", EDGE_REGION, "--function-name", name
    )
    if deleted.returncode == 0:
        print(f"deleted function {name}", file=out)
    elif "ResourceNotFoundException" in deleted.stderr:
        print(f"function {name} is already gone", file=out)
    elif "replicated function" in deleted.stderr:
        print(
            f"function {name} still has replicas: AWS removes them a few hours "
            "after the distribution is deleted; run cleanup again later",
            file=out,
        )
        code = EXIT_INVALID
    else:
        print(f"error: {deleted.stderr.strip()}", file=sys.stderr)
        return EXIT_INVALID
    regions = _aws(
        "ec2",
        "describe-regions",
        "--region",
        EDGE_REGION,
        "--query",
        "Regions[].RegionName",
        "--output",
        "text",
    )
    if regions.returncode != 0:
        print(f"error: {regions.stderr.strip()}", file=sys.stderr)
        return EXIT_INVALID
    for where in regions.stdout.split():
        group = f"/aws/lambda/{EDGE_REGION}.{name}"
        if (
            _aws(
                "logs", "delete-log-group", "--region", where, "--log-group-name", group
            ).returncode
            == 0
        ):
            print(f"deleted log group {group} in {where}", file=out)
    return code


def cmd_init(args: argparse.Namespace, out: TextIO) -> int:
    """Ask questions, then write a minimal, commented configuration file."""
    from .wizard import (
        Aborted,
        ConsolePrompter,
        Lookups,
        from_sample,
        interview,
    )

    target = Path(args.output)
    if target.exists() and not args.force:
        print(
            f"error: {target} exists; choose another -o or add --force",
            file=sys.stderr,
        )
        return EXIT_USAGE
    ask = ConsolePrompter(out=out)
    lookups = Lookups(offline=args.offline)
    try:
        if args.sample:
            sample = SAMPLES / f"{args.sample}.yaml"
            if not sample.exists():
                names = ", ".join(sorted(p.stem for p in SAMPLES.glob("*.yaml")))
                print(f"error: no sample {args.sample}; try {names}", file=sys.stderr)
                return EXIT_USAGE
            draft = from_sample(sample, ask, lookups, args.plain)
        else:
            draft = interview(ask, lookups, args.plain)
    except Aborted as exc:
        print(f"\nStopped: {exc}. Nothing was written.", file=out)
        return EXIT_INVALID
    print("", file=out)
    _summary(str(target), draft.result, out)
    if not draft.ok or draft.result.deployment is None:
        print(
            "Nothing was written: fix the answers above and run init again.", file=out
        )
        return EXIT_INVALID
    plan = build_plan(draft.result.deployment)
    _print_plan(plan, False, out)
    _print_cost(_cost(draft.result.deployment, plan), out)
    print("\n" + draft.text, file=out)
    if not args.yes and not ask.confirm("write", f"Write {target}?", True):
        print("Nothing was written.", file=out)
        return EXIT_OK
    target.write_text(draft.text, encoding="utf-8")
    print(
        f"Wrote {target}. Next: n8n-on-aws deploy -f {target} --dry-run",
        file=out,
    )
    return EXIT_OK


def cmd_overview(args: argparse.Namespace, out: TextIO) -> int:
    """One dashboard across the deployments of a region, found by their stack tag."""
    from . import overview

    if args.deploy and args.delete:
        print("--deploy and --delete exclude each other", file=out)
        return EXIT_USAGE
    runner = getattr(args, "runner", None)
    region = args.region or _default_region(runner)
    if not region:
        print("no region: pass --region or set one with `aws configure`", file=out)
        return EXIT_USAGE
    cli = overview.AwsCli(region, runner)
    try:
        if args.delete:
            overview.delete(cli)
            print(f"Deleted dashboard {overview.DASHBOARD_NAME} in {region}.", file=out)
            return EXIT_OK
        deployments = overview.discover(cli)
        body = overview.build_body(deployments, region)
        print(f"{len(deployments)} deployment(s) in {region}:", file=out)
        for d in deployments:
            print(
                f"  - {d.name}: {len(d.alarms)} alarms, {len(d.services)} services",
                file=out,
            )
        if args.deploy:
            overview.put(cli, body)
            print(f"\nDashboard written: {overview.url(region)}", file=out)
        else:
            print(
                "\nDry run: nothing written. Use --deploy to write the dashboard.",
                file=out,
            )
            if args.format == "json":
                print(json.dumps(body, indent=2), file=out)
        finding = overview.cost_finding(overview.count_other_dashboards(cli))
        if finding is not None:
            print("", file=out)
            _print_findings([finding], out)
    except overview.OverviewError as error:
        print(f"overview: {error}", file=out)
        return EXIT_INVALID
    return EXIT_OK


def _default_region(runner: Runner | None) -> str | None:
    from .wizard.lookups import Lookups

    return Lookups(runner=runner).default_region()


def cmd_schema(args: argparse.Namespace, out: TextIO) -> int:
    schema = Deployment.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "n8n-on-aws configuration (v1)"
    text = json.dumps(schema, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"wrote {args.output}", file=out)
    else:
        out.write(text)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="n8n-on-aws",
        description="Deploy n8n on AWS from one YAML file.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def with_file(p: argparse.ArgumentParser) -> None:
        p.add_argument("-f", "--file", required=True, help="configuration file")
        p.add_argument(
            "--set",
            action="append",
            default=[],
            metavar="KEY=VALUE",
            help="override a value, e.g. --set topology.mode=queue (repeatable)",
        )

    p = sub.add_parser("init", help="answer questions, get a commented n8n.yaml")
    p.add_argument("-o", "--output", default="n8n.yaml", help="file to write")
    p.add_argument("--force", action="store_true", help="overwrite the file")
    p.add_argument(
        "--offline", action="store_true", help="no AWS lookups; type every value"
    )
    p.add_argument("--plain", action="store_true", help="no comments in the file")
    p.add_argument(
        "--from", dest="sample", metavar="SAMPLE", help="start from a sample"
    )
    p.add_argument("--yes", action="store_true", help="write without asking")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("validate", help="check the file against schema and rules")
    with_file(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("plan", help="show the resolved deployment")
    with_file(p)
    p.add_argument("--show-env", action="store_true", help="print n8n variables")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument(
        "--cost", action="store_true", help="detail the monthly cost estimate"
    )
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("deploy", help="deploy to AWS with the CDK CLI")
    with_file(p)
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="validate, plan and synthesize locally; no AWS call",
    )
    p.add_argument("--show-env", action="store_true", help="print n8n variables")
    p.add_argument("-o", "--output", help="where to write templates (dry run)")
    p.add_argument(
        "--yes", action="store_true", help="do not ask to approve IAM changes"
    )
    p.set_defaults(func=cmd_deploy)

    p = sub.add_parser("diff", help="compare with the deployed stacks")
    with_file(p)
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("destroy", help="delete the stacks (data is retained)")
    with_file(p)
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=cmd_destroy)

    p = sub.add_parser(
        "cleanup",
        help="delete what outlives destroy (log groups, edge function, DNS record)",
    )
    with_file(p)
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument(
        "--purge",
        action="store_true",
        help="also delete the retained encryption key secret and database snapshots",
    )
    p.set_defaults(func=cmd_cleanup)

    p = sub.add_parser(
        "overview", help="one dashboard across the deployments of a region"
    )
    p.add_argument("--region", help="region to look at (default: the AWS CLI one)")
    p.add_argument("--deploy", action="store_true", help="write the dashboard")
    p.add_argument("--delete", action="store_true", help="delete the dashboard")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.set_defaults(func=cmd_overview)
    p = sub.add_parser("schema", help="print the JSON Schema of the file")
    p.add_argument("-o", "--output", help="write to this file")
    p.set_defaults(func=cmd_schema)
    return parser


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    """Entry point; returns the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    code: int = args.func(args, out or sys.stdout)
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
