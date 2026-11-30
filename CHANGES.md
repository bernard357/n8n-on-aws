# Changes

## Unreleased
- Workflow role (#20):
  - `aws.workflow_role`, `kind: create` (default), `existing` or `none`: the role `<name>-workflows`
    has no permission, trusts the n8n task role, takes `managed_policies` and the permissions
    boundary, and its ARN is the stack output `WorkflowRoleArn`
  - `N8N_AWS_SYSTEM_CREDENTIALS_ACCESS_ENABLED=true` is set on every n8n process when a workflow
    role is in use, so that the AWS (Assume Role) credential can use system credentials
  - `plan` and `deploy` print the role ARN, and the trust statement for an `existing` role
  - `destroy` lists the policies attached to the role outside the stack, stops with a hint, and
    detaches them after confirmation
  - `bedrock-runtime` joins `network.vpc.endpoints`; new rule `T23`; the role on EKS is `C1`
  - `n8n-on-aws init` asks whether to create, reuse or turn off the role
  - new guide: reach AWS services from workflows
  - smoke-tested as `n8n-s20` (`minimal`, eu-west-3): the AI Agent with a Bedrock chat model was
    denied before any policy, answered with a Nova Micro policy attached in IAM, and was denied for
    Nova Lite; `destroy` stopped with a hint without a terminal, then detached the policy and deleted
    the role, and `cleanup --purge` left nothing behind

- Documentation rework: one progressive, friendly guide (#19):
  - four sidebar groups, "Start here", "Guides", "Reference" and "Design notes", and "Concepts" in the top navigation
  - new pages: why, n8n, concepts, troubleshooting, finding codes, and the guides custom domain, login wall, scale to workers, existing resources, EKS, back up and restore, and upgrade n8n
  - the configuration reference is now a key-by-key table per section, and its design principles moved to `configuration-design-workbook.md`; the EKS section and the restore runbook became guides
  - the finding codes moved out of the CLI reference into `finding-codes.md`
  - `tests/test_docs.py` fails when a key of the schema is missing from the reference, or a finding code is missing from `finding-codes.md`
  - the six design pages lose their numbers, `§` references, research markers and hard wrapping, gain front matter and an opening that states the question and the decision, and the open questions became closed answers or issue #23
  - `cli-design-workbook.md` and `shapes.md` match the code: `status`, `samples` and `--require-approval` are marked as never built, the shapes are ordered by cost, and every cost comes from `plan --cost` in us-east-1
  - `license` replaces `licence`, and shell blocks have no `$` prompt
  - the README links to the site for the runtimes, the shapes and the operation
  - the hint of finding `T8` no longer says that `origin: alb` encrypts the hop from CloudFront: both origins use plain HTTP, and the VPC origin only keeps the hop inside the VPC

## v261130

First release. One YAML file becomes AWS CDK stacks for n8n, from one Fargate task to EKS and multi-main, with licence and FinOps rules, and the documentation is published as a site.

- Documentation site and release preparation (#18):
  - the design notes move to `documentation/` and are published with VitePress on GitHub Pages;
    the market notes (landscape, target users, blog skeleton) move to the private repository
    `n8n-on-aws-steering`
  - new pages: getting started, shapes, architecture, CLI reference and operating
  - `uv.lock` is committed and `make setup` uses `uv sync --extra dev`
  - CI tests Python 3.12 and 3.13 and prints the coverage report
  - `deploy-pypi.yml` publishes with Trusted Publishing on a CalVer tag (`vYYMMDD`)
  - `CONTRIBUTING.md`, `SECURITY.md` and issue forms
  - `minimal.yaml` and `backup-cross-region.yaml` pin `n8n.version`, so `plan` shows no `T14`
- `destroy` and `cleanup` leave nothing behind (#16):
  - `destroy` stops with a hint on a protected database outside `environment: dev`
  - `cleanup` without `--yes` prints its question and fails without a terminal, instead of
    blocking on `input()`
  - `cleanup` matches the log groups of every stack (provider log groups included), in the
    deployment region, us-east-1 and the backup copy region, and `/aws/containerinsights/<name>/`
    on EKS
  - `cleanup` deletes the ACM validation CNAMEs of a certificate the tool created
  - `cleanup --purge` deletes the retained encryption key secret and the database snapshots,
    after listing them
  - smoke-tested as `n8n-s16` (production, Aurora Serverless, CloudFront, created certificate):
    the hint, the prompt failure and `cleanup --purge` left no log group, secret, snapshot or DNS
    record behind
- `make rebase` and `make push` (#17): rebase onto `main` on the remote, then push, as in the
  sibling projects
- CloudFront in front of EKS (#11):
  - `ingress.kind: cloudfront` with `origin: alb` and the `cloudfront-cognito` wall now
    synthesize on EKS: the controller's ALB is internal, admits only CloudFront's prefix list,
    and is reached through a VPC origin
  - the ALB gets a fixed name, `<name>-n8n`, and a custom resource waits for it after the Helm
    release; `ingress.domain` now points at it, or at CloudFront, without a manual step, and the
    `IngressHostnameCommand` output becomes `LoadBalancerDns`
  - `ingress.waf` puts a web ACL on the EKS ALB through the `wafv2-acl-arn` annotation
  - the CloudFront code of the ECS stack moved to `cdk/front.py`, shared by both stacks; the
    ECS templates are byte-identical
  - the dashboard on EKS gains the CloudFront, load balancer, firewall and login sections
  - `finops.schedule: office-hours` on EKS is reported as ignored (`C2`); no `C1` finding is
    left
  - smoke-tested as `n8n-eks2`: sign-in through the edge wall, webhooks without it, an internal
    ALB open only to CloudFront, and nothing left after `destroy` and `cleanup` beyond #16
- EKS smoke test of `eks-new-cluster` on a real account (#11): deployed, a workflow ran on a
  worker, KEDA scaled workers 1 → 3 → 1 on ElastiCache Serverless, then destroyed with nothing
  left but the retained secret. Fixes found by the test:
  - the OCI chart repository is passed whole to the kubectl handler
  - the synchronized secret holds the host, port and protocol that chart 1.21 reads from it
  - the namespace is deleted before KEDA and External Secrets, so their finalizers can run
  - Auto Mode puts all the Ingresses of the release on one ALB, through `IngressClassParams`
- Bigger default tasks, to avoid out-of-memory kills (#6): n8n 2.37.1 and its runner were killed
  (exit 137, restart loop) in the `nano` size of 0.25 vCPU / 0.5 GiB. `nano` now gets 0.5 vCPU / 1 GiB,
  `small` and the `main` and `webhook` defaults 0.5 vCPU / 2 GiB, which adds about $0.70 a month to
  `nano` and $2.60 to `small`. New `T22` warning for a role under 1 GiB
- n8n on EKS with the official Helm chart, `runtime.platform: eks` (#11):
  - a `<name>-n8n` stack of its own replaces the ECS service stack; network and data stacks are
    shared. The chart is pinned (`runtime.eks.chart.version`, `1.21.0`) and its values are
    generated from the plan, so roles, sizes, environment, runners and secrets match ECS
  - new cluster: EKS Auto Mode or a managed Graviton node group, access entries for
    `admin_role_arns`; existing cluster: looked up by name, with an access entry for the
    `kubectl` role, and add-ons installed only when asked
  - KEDA scales workers on the BullMQ waiting list (`{n8n}:jobs:wait` on ElastiCache
    Serverless); without KEDA, the chart's HPA on CPU with a `C2` warning
  - External Secrets syncs Secrets Manager into one Kubernetes secret, and EKS Pod Identity
    gives the `n8n` service account its S3 access; new option `runtime.eks.external_secrets`
  - ALB through the controller: one group of Ingresses, the Cognito or OIDC wall on the editor
    paths, public paths without it, `/metrics` answers 404
  - the dashboard gains a Kubernetes section (pod and node metrics through Container Insights)
    and the coverage check knows EKS clusters and node groups
  - `T20` rejects `compute: fargate`, `T21` rejects `load_balancer_controller: install` on an
    existing cluster; CloudFront in front of EKS stays a `C1` finding
  - `init` offers EKS; the `C1` finding is gone for `eks-new-cluster` and `eks-existing-cluster`
  - new dependency: `aws-cdk.lambda-layer-kubectl-v35`; `aws-cdk-lib` is now `>=2.277`
- `n8n-on-aws overview`, one dashboard across the deployments of a region (#13):
  - deployments are found by the `n8n-on-aws:deployment` tag of their `<name>-n8n` stacks, with
    alarms, services, ingress and database read from the stack resources, so `prod` and `prod-eu`
    never mix
  - one row per deployment: alarm status, service CPU and running tasks, CloudFront or load balancer requests and
    5xx, database capacity, and links to the editor, the deployment's dashboard and Cost Explorer
  - written with `--deploy` as `n8n-on-aws-overview` (no stack), removed with `--delete`; without
    either flag it lists what it found and writes nothing
  - `F10` reports the dashboard cost when the account holds more than 3
  - the choice of a generated dashboard over metric search expressions is recorded in
    `documentation/cli-design-workbook.md`

- Cross-region backup copies, `backup.cross_region` (#12):
  - a `<name>-backup-copy` stack in the copy region with a KMS key and a backup vault, both
    retained; the daily rule of the backup plan gets a copy action to that vault, kept for
    `backup.retention_days`
  - the n8n encryption-key secret that n8n-on-aws creates is replicated to the copy region
    with the copy key, so a restored database stays readable
  - `T19` rejects a copy without `aws-backup` or in the deployment region, and warns when an
    existing encryption key secret is not replicated; `F11` costs the copy; the `C2` warning
    is gone
  - the dashboard has a Backups section (backup and copy jobs) and alarms on failed jobs
  - `destroy` says what stays in the copy region and how to remove it; the restore runbook is in
    4.6 of the grammar doc
  - the role of the backup plan also carries the restore policy, without which a restore of a
    copied recovery point is refused
  - `cleanup` also clears the helper log groups in the copy region; `plan` lists the copy stack
  - new sample `backup-cross-region.yaml`
- ECS on EC2 capacity, `runtime.ecs.capacity: ec2` (#10):
  - an Auto Scaling group of ECS-optimized Amazon Linux 2023 hosts (arm64 by default) with
    IMDSv2, encrypted gp3 root volumes and an ECS capacity provider with managed scaling and
    draining; with `topology.workers.spot`, a second Spot group from zero takes the workers after
    the first
  - grammar: `runtime.ecs.ec2.instance_types`, `min`, `max`, `spot_max`, `root_volume_gib`
  - `T17` rejects CloudFront to the task, a VPC without NAT and an existing cluster; it checks that
    instance types match the architecture; `T18` checks that tasks fit on the instance type and
    warns when the hosts run out of network interfaces at full scale
  - services are deleted before the capacity providers, and managed termination protection stays
    off, so `destroy` is never blocked
  - the dashboard has an ECS hosts section (instances, cluster reservation, instances leaving)
  - the cost estimate counts hosts and their volumes; `plan` adds `F9`, EC2 against Fargate for
    the same tasks; `make prices` also fetches EC2 instance and gp3 prices
  - `init` offers EC2 hosts, with only the instance types the tasks fit on
  - new sample `ec2-capacity.yaml`
  - smoke test of `ec2-capacity` behind an ALB with a custom domain (eu-west-3): n8n answered
    on `/healthz`; the Spot group started two hosts from zero when workers scaled; a drained
    host handed its worker task to another before stopping; `destroy` deleted the services,
    capacity providers and groups without help, and no instance, volume, launch template or
    cluster was left. Left behind: the final Aurora snapshot and the n8n encryption key secret
    (retained data), and the ACM validation CNAME in the hosted zone

- `n8n-on-aws init`, an assistant that writes a minimal, commented `n8n.yaml` (#9):
  - questions in the order of the decision tree: name and region, size with each profile's
    estimated cost, edition and declared use (Sustainable Use License), environment and office
    hours, ECS or EKS, network, database, queue, S3 files, ingress, domain and certificate, login
    wall and WAF, budget
  - read-only lookups through the AWS CLI (zones, certificates, VPCs and subnets, databases,
    caches, secrets, EKS clusters); `--offline` asks for every value instead
  - the file goes through the same rules as `validate`; nothing is written on errors; keys equal
    to the profile's are left out
  - `--from SAMPLE`, `--plain`, `-o`, `--force`, `--yes`; no new dependency
- Recycled from the `n8n-deployment` prototype (#15):
  - CI on GitHub Actions: lint, sample validation, tests and a JSON Schema check, without AWS
    credentials
  - a "Choosing a runtime" table in the README
  - `n8n.telemetry` (default `false`) sets `N8N_DIAGNOSTICS_ENABLED`, which n8n turns on by default
  - its EKS adapter and ECS-on-EC2 capacity code are kept on #11 and #10
- Monthly cost estimate (#8):
  - `plan` prints the estimate; `plan --cost` details fixed and usage parts per component, with
    the assumptions and the date of the prices; `--format json --cost` carries it for CI
  - prices from the AWS Price List API in a dated table for 13 regions, refreshed by
    `make prices`; `plan` makes no AWS call
  - `finops.usage` holds the traffic assumptions, with defaults per profile
  - `finops.max_monthly_usd` stops `plan` and `deploy` when the estimate is above it (`F2`)
- Teardown fixes from the smoke test of #4–#6:
  - the edge login wall's SSM parameter belongs to the us-east-1 stack; the n8n stack only fills
    it in, so no custom resource runs and recreates its log group during `destroy`
  - `n8n-on-aws cleanup` works for every deployment: it deletes the `/aws/lambda/<name>-*` log
    groups that CDK's helper functions leave, then the retained Lambda@Edge function and its
    log groups in every region
- AWS WAF and the IP allow-list on CloudFront (#7):
  - `ingress.cloudfront.waf: managed` creates a web ACL of scope CLOUDFRONT in us-east-1 with
    a rate limit and two AWS managed rule groups; `existing` attaches a global web ACL
  - `auth.mode: ip-allowlist` on CloudFront blocks other addresses except on the public paths
  - every web ACL also blocks `/metrics` whatever its case, when n8n serves it
  - one builder for the ALB and CloudFront web ACLs; dashboard "Firewall" section; web ACLs are
    part of the coverage check
  - rules `T6` (global scope for CloudFront; no allow-list on an existing web ACL), `F8` (cost)
  - `split-webhooks` now synthesizes
- Cognito login wall at CloudFront with Lambda@Edge, `auth.mode: cloudfront-cognito` (#6):
  - a viewer-request function in us-east-1 runs the code flow with PKCE on a public app client
    and checks the ID token on every editor request; no client secret exists
  - public paths have CloudFront behaviors without the function
  - the pool and client IDs reach the function through an SSM parameter in us-east-1
  - dashboard section "Login wall": Lambda@Edge errors seen by CloudFront, and invocations,
    errors and duration in the regional edge cache regions of the deployment's continent, where
    Lambda@Edge reports (a Paris user is served from eu-central-1 and eu-west-2, not eu-west-3).
    No alarm: CloudWatch alarms cannot read another region.
  - `n8n-on-aws cleanup` deletes the retained function and its log groups in every region, once
    AWS has removed the replicas
  - rules: `T7` (a domain is needed; at most 10 extra public paths), `F7` (cost)
  - `nano` and `small-team` now synthesize
- Worker scaling on queue depth and n8n metrics in CloudWatch (#5):
  - a CloudWatch agent sidecar on main publishes n8n's queue gauges to the `n8n-on-aws`
    namespace; `observability.prometheus: cloudwatch` adds five process metrics
  - workers scale out on waiting jobs, also from zero, and in when the jobs in flight fit on one
    worker less for `topology.workers.scale_in_minutes`; a CPU policy only scales out
  - `/metrics` answers 404 at the ALB and at CloudFront, because n8n serves it without authentication
  - dashboard sections "Queue jobs" and "n8n process", and a queue backlog alarm
  - rules `T16` (CPU scaling cannot start from zero workers; CPU target is a percentage) and `F6`
    (cost of the published metrics)
- Design assumptions checked against the n8n 2.48.6 source (#4):
  - the login wall now also lets through n8n's instance-level MCP server and its OAuth
    endpoints (`/mcp-server/*`, `/mcp-oauth/*`, `/.well-known/oauth-*`), signed binary-data
    links (`/rest/binary-data/signed`) and the OAuth client metadata document
  - `N8N_AVAILABLE_BINARY_DATA_MODES` is no longer set: n8n marks it safe to remove. The binary
    data mode stays explicit, because n8n defaults to `filesystem` outside queue mode.
  - FinOps finding `F3`: Aurora with `min_acu: 0` never pauses while n8n runs, because n8n keeps a
    connection open and pings every 2 seconds
- CloudWatch dashboard per deployment, generated from the synthesized resources (#3):
  - sections for CloudFront or the ALB, each n8n role, runners, logs, the database,
    queue, EFS, bucket, NAT and origin-updater Lambda, only when they exist
  - external resources are shown as "not monitored here"
  - a coverage test fails when a monitored resource type has no widget
  - `observability.dashboard` (`enabled`, `period_minutes`, `range`); off on `nano`
  - the `DashboardUrl` output; `plan` and `deploy --dry-run` show the dashboard
- Alarms are always created and notify only when emails are set. New alarms: main
  down, unhealthy targets, database capacity, CPU or storage, queue throttling or
  memory, EFS I/O limit, NAT port errors or instance status, origin-updater errors.
- The node-based ElastiCache replication group is named `<name>-queue`.
- Smoke test of `minimal` and a queue-mode shape (ALB, workers, ElastiCache
  Serverless, NAT, Container Insights): every dashboard widget showed data, except
  S3 storage metrics, which S3 reports daily and only for non-empty buckets. Fix:
  ElastiCache Serverless is reached with n8n's plain Redis client
  (`QUEUE_BULL_REDIS_HOST`), because its cluster client fails there over TLS and
  workers exited with "Failed to refresh slots cache".
- FinOps rule `F5`: dashboard and alarm costs; production without a dashboard.
- Smoke test of the split topology behind an HTTPS ALB with a Cognito login wall,
  on a real sub-domain: the editor and `/rest/*` redirect to Cognito, while
  `/webhook/*` and `/form/*` reach the webhook processors without a login. Every
  dashboard widget showed data. The log error tables no longer match n8n migration
  names such as `RemoveFailedExecutionStatus`.
- CDK synthesis on ECS Fargate (#2):
  - created or existing VPC, with NAT none, instance, single or per-AZ
  - Aurora Serverless v2, provisioned Aurora, RDS, external PostgreSQL, or SQLite on EFS
  - ElastiCache Serverless, node-based ElastiCache or external Redis
  - created or existing bucket with safe lifecycle rules; retained secrets; KMS; AWS Backup
  - one service per n8n role with an `n8nio/runners` sidecar
  - ALB with webhook routing, stickiness for multi-main, and Cognito or OIDC login
    that keeps webhook paths open; regional WAF
  - CloudFront to the ALB (VPC origin) or straight to the task (no ALB, no NAT)
  - budgets, cost anomaly alerts, office-hours schedules, alarms
- Smoke-tested `minimal` on a real account, which surfaced these fixes:
  - the runners sidecar image is pulled from Docker Hub (`n8nio/runners`), because
    `docker.n8n.io` does not serve it
  - ECS services are deleted before the cluster's capacity provider association, which
    otherwise blocks rollbacks and deletes
  - n8n 2.30 and later get `N8N_WEBHOOK_URL` only, not the deprecated `WEBHOOK_URL`
  - Lambda log groups are created with the stacks and deleted with them
  - `deploy` lists the regions that need a CDK bootstrap
- `deploy --dry-run` synthesizes locally. `deploy`, `diff` and `destroy` run the CDK CLI.
- Existing VPCs now list their `availability_zones`. `auth.oidc` lists the provider
  endpoints the ALB needs.
- Configuration model for `n8n-on-aws/v1`, as strict pydantic models with kind-discriminated
  `create` / `existing` / `external` resources, and `nano` to `xlarge` profiles.
- Rule engine:
  - topology and AWS rules (`T1`–`T15`)
  - n8n licence enforcement (`L1`–`L10`): community usage boundaries, edition-gated
    features, and gates that also apply to raw `n8n.env`
  - FinOps rules (`F1`–`F5`)
- CLI: `validate`, `plan` (text or JSON, `--show-env`), `deploy --dry-run`, `schema`,
  with `--set key=value` overrides.
- JSON Schema in `schema/n8n-on-aws.v1.json` for editor completion.
- Nine sample configurations, from `minimal` to `enterprise-ha`, on ECS and EKS.
- Research and design notes in `docs/research`.

### Metrics

- test coverage: 93% (339 tests)
- python: 17371 lines (53 files)
- markdown: 2048 lines (17 files)
