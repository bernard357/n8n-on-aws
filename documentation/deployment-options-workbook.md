---
title: n8n deployment options on AWS
description: The n8n processes, the AWS building block chosen for each option, and the validation rules that follow.
---

# n8n deployment options on AWS

This note answers one question: which n8n processes and which AWS services does a deployment need, and what are the options for each? It decided that the file describes n8n (topology, database, queue, storage, login wall) and that each option maps to one AWS building block, from one Fargate task to EKS.

Read it to understand why the samples look as they do. For a first deployment, start with [getting started](/getting-started). For the vocabulary, see [concepts](/concepts).

Sources: n8n docs on queue mode, external storage, database, task runners, deployment and execution variables, SSO, and the [2.0 breaking changes](https://docs.n8n.io/changelog/v20-breaking-changes.md), read 2026-11-18. Where the documents contradict each other or say nothing, a section below states the choice made and how it was checked.

## n8n process roles

| Role | Command | Serves | Scaling |
|---|---|---|---|
| **main** | `n8n start` | Editor UI, REST and public API, `/webhook-test/*`, triggers and schedules (leader), pruning | 1, or ≥ 2 with multi-main (Enterprise) |
| **webhook** | `n8n webhook` | `/webhook/*`, `/webhook-waiting/*` (and forms, see [public paths](#public-paths)) | Horizontal, on CPU or requests |
| **worker** | `n8n worker --concurrency=N` | Executions pulled from the BullMQ queue (Redis) | Horizontal, on CPU or **queue depth** |
| **runner** | `n8nio/runners` image (sidecar) | Code node JS and Python (external mode) | One sidecar per main or worker that executes code |

From 2.0, task runners are on by default and internal mode is deprecated (removal planned for 3.0). In production, **every executing container gets an `n8nio/runners` sidecar pinned to the same version as `n8nio/n8n`**, sharing `N8N_RUNNERS_AUTH_TOKEN`, with `N8N_RUNNERS_MODE=external`.

## Topology ladder (folding vs. splitting)

| Topology | Processes | Requires | Use when |
|---|---|---|---|
| `single` | 1 main (regular mode) + runner | SQLite **on EFS** or PostgreSQL | Trial, personal, < ~10 executions/minute |
| `queue` | 1 main + N workers | PostgreSQL + Redis, `EXECUTIONS_MODE=queue` everywhere | Steady load, long or CPU-heavy workflows |
| `split` | 1 main + M webhook + N workers | as `queue` + ALB path routing, `N8N_DISABLE_PRODUCTION_MAIN_PROCESS=true` | Webhook bursts must not slow the editor |
| `multi-main` | ≥ 2 main + M webhook + N workers | as `split` + **Enterprise** + sticky sessions + `N8N_MULTI_MAIN_SETUP_ENABLED=true` | HA editor and triggers, zero-downtime upgrades |

"Folded" is `single`: everything in one task. "Split" separates the front-end (main, webhook) from the execution engine (workers). `OFFLOAD_MANUAL_EXECUTIONS_TO_WORKERS=true` is recommended in queue topologies. Without it, main also needs a runner sidecar for manual runs.

## Axes and AWS options

### Runtime {#runtime}

| Option | AWS building blocks | Notes |
|---|---|---|
| `ecs` + `fargate` (**default**) | ECS service per role, Fargate arm64 (Graviton) | Serverless, cheapest to operate |
| `ecs` + `fargate-spot` | Capacity provider strategy (base on Fargate, rest on Spot) | Workers only, recommended. Main on Spot loses triggers on interruption |
| `ecs` + `ec2` | Auto Scaling group of ECS-optimized AL2023 hosts (Graviton by default), capacity provider with managed scaling and draining; a second Spot group, from zero, for workers | Steady loads, Savings Plans or Reserved Instances, more memory per vCPU. Tasks keep `awsvpc` (one security group per task) but get no public IP: a NAT is required and CloudFront goes through the ALB (`T17`). Each host holds as many tasks as it has network interfaces minus one, unless ENI trunking is on (`T18`) |
| `eks` (new cluster) | EKS **Auto Mode** (default) or managed node group (Fargate profiles are rejected, `T20`) | Official n8n Helm chart, KEDA on Redis, External Secrets, Pod Identity, AWS LB Controller (built in with Auto Mode). Details in the grammar, section 4.7 |
| `eks` (existing cluster) | Namespace + Helm release + Pod Identity associations | We don't own the cluster: KEDA and External Secrets are installed on request, the load balancer controller must exist (`T21`). The ALB, found by name, can sit behind CloudFront as on ECS |

### Database (PostgreSQL; MySQL is removed in 2.0) {#database}

| Option | Notes |
|---|---|
| `sqlite` | `single` topology only, on **EFS** (Fargate tasks are ephemeral). Not valid with queue. |
| `aurora-serverless` (**default** for create) | Aurora PostgreSQL Serverless v2, `min_acu: 0` allows scale-to-zero (adds cold-start latency, see note). Optional readers. |
| `aurora` | Provisioned instances, Multi-AZ, optional I/O-Optimized |
| `rds` | RDS PostgreSQL, single-AZ or Multi-AZ, gp3 |
| `external` | "Alien" database: an existing Aurora or RDS in the account, or anywhere reachable. Host, port, database, schema, plus a Secrets Manager secret for credentials. Optional security group to authorize ingress. TLS via `DB_POSTGRESDB_SSL_*`; for AWS, mount the RDS CA bundle. |

Note on `min_acu: 0` (**checked against n8n 2.48.6 source on 2026-11-19**): an Aurora Serverless v2 instance pauses only when no user connection is open. n8n pings the database every 2 seconds (`DB_PING_INTERVAL_SECONDS`) and closes idle pool connections only after 30 seconds (`DB_POSTGRESDB_IDLE_CONNECTION_TIMEOUT`), so **Aurora never pauses while any n8n task runs**. Scale-to-zero pays off only when an office-hours schedule stops every n8n service. The `F3` finding says so. **Measured on 2026-11-19** (eu-west-3, n8n 2.48.6, `min_acu: 0`): capacity stayed at 0.5 ACU for 45 minutes of n8n uptime; once every n8n task was stopped, Aurora paused about 5 minutes later. Starting main again, n8n reached its editor 20 seconds after its process started, against 5 seconds with a running database: resuming Aurora adds about 15 seconds. Size pool usage too: `DB_POSTGRESDB_POOL_SIZE` (default 2) × tasks × roles < `max_connections`.

Aurora DSQL is **excluded**: it is not compatible enough with PostgreSQL for n8n's TypeORM migrations (foreign keys, sequences).

### Queue (Redis protocol; required for `queue`, `split`, `multi-main`) {#queue}

| Option | Notes |
|---|---|
| `elasticache-serverless` (**default** for create) | Valkey, TLS mandatory (`QUEUE_BULL_REDIS_TLS=true`). Its endpoint is a proxy that n8n reaches with a plain client (`QUEUE_BULL_REDIS_HOST`, not `QUEUE_BULL_REDIS_CLUSTER_NODES`: n8n's cluster client fails over TLS with "Failed to refresh slots cache", found by the #3 smoke test). Keys still live in slots, so BullMQ needs a hash-tagged prefix (`QUEUE_BULL_PREFIX={n8n}`). |
| `elasticache` | Valkey or Redis OSS node-based, cluster mode disabled, 1 primary + replicas, Multi-AZ failover |
| `external` | Existing Redis endpoint + auth secret, TLS flag |

Sentinel is not documented by n8n, so we don't support it. Use `N8N_REDIS_KEY_PREFIX` when Redis is shared.

### Worker scaling and n8n metrics

n8n publishes its queue as Prometheus gauges on the **main** instance only (`N8N_METRICS_INCLUDE_QUEUE_METRICS=true`, refreshed every 20 seconds): `n8n_scaling_mode_queue_jobs_waiting`, `…_active`, `…_completed` and `…_failed`. A job waits only when every worker is at its concurrency, so one waiting job already means "more workers".

- A CloudWatch agent sidecar in the main task scrapes `localhost:5678/metrics` every 30 seconds and writes the selected metrics as EMF logs (`/n8n-on-aws/<name>/metrics`). CloudWatch turns them into metrics of the `n8n-on-aws` namespace, dimension `Deployment`.
- **Scale out**: step scaling on the waiting jobs (2 minutes): +1 worker from 1 job, +2 from `target`, +4 from 3 × `target`. It works from zero workers, so `workers.min: 0` is allowed with queue depth.
- **Scale in**: −1 worker when `waiting + active − (running − 1) × concurrency ≤ 0` for `scale_in_minutes`, that is, when the jobs in flight fit on one worker less. Running workers come from the `SampleCount` of the service's CPU metric, so Container Insights is not needed.
- **Safety net**: a CPU target (80 %) that only scales out. When the queue metrics are missing, the scaling alarms have no data and do nothing, so workers never scale in on a broken metric.
- `/metrics` has no authentication in n8n, so it answers **404 at the ALB** (listener rule) and **at CloudFront** (a CloudFront Function on `/metrics*`). Path matching is case-sensitive there, while n8n's router is not: behind `auth.mode: none`, `/METRICS` still reaches n8n. A login wall covers it.
- **Measured on 2026-11-19** (concurrency 5, `target: 5`, `scale_in_minutes: 3`, `min: 0`, `max: 3`): 180 webhook calls, each job waiting 30 seconds. Jobs waited from 14:42; the scale-out alarm fired at 14:43:33 and set 3 workers, running by 14:45:39; 15 jobs ran at a time (3 × 5); all 181 jobs completed, none failed. After the queue emptied at 14:53, workers went 3 → 2 → 1 → 0 at 14:57, 15:01 and 15:05.
- `observability.prometheus: cloudwatch` adds five process metrics (active workflows, event loop lag p99, heap, resident memory, leader). Each published metric costs about $0.30 a month (`F6`).

### Binary and execution data

| Setting | Options | License |
|---|---|---|
| `binary_data.mode` | `database` (queue default in 2.x), `filesystem` (`single` only, needs EFS), `s3` | `s3`: Business/Enterprise |
| `execution_data.mode` | `database` (default), `s3` | `s3`: Business/Enterprise |
| bucket | `create` (SSE-KMS or S3, Block Public Access, TLS-only policy, lifecycle on `workflows/` prefix only) or `existing` (name + optional KMS key, prefix) | |

S3 auth uses the task or pod role with `N8N_EXTERNAL_STORAGE_S3_AUTH_AUTO_DETECT=true`, so there are no access keys. Never put a whole-bucket lifecycle rule on a bucket that holds execution data. Versioned buckets need `NoncurrentVersionExpiration`. **Checked against n8n 2.48.6 source on 2026-11-19:** when `N8N_DEFAULT_BINARY_DATA_MODE` is unset, n8n uses `filesystem` in regular mode and `database` in queue mode. On Fargate, `filesystem` without EFS loses files with the task, so we always set the mode. `N8N_AVAILABLE_BINARY_DATA_MODES` is deprecated ("safe to remove"), so we no longer set it. In `database` mode, files are capped at 512 MiB (`N8N_BINARY_DATA_DATABASE_MAX_FILE_SIZE`, at most 1024 because of the PostgreSQL `bytea` limit).

Beyond n8n's own use, the same bucket can be exposed to workflows ("heavy data exchanges") through the role's IAM policy on an `exchange/` prefix, so the AWS S3 node needs no static keys.

### Ingress

Two first-class paths: **CloudFront** (`ingress.kind: cloudfront`, default for small teams, no fixed floor when its origin is the task itself) and **ALB** (`ingress.kind: alb`, default for AWS practitioners from `medium` up). Costs and origin choices are in [finops-workbook.md](finops-workbook.md).

| Option | Notes |
|---|---|
| ALB (**default**) | HTTPS with an ACM certificate (create with a Route 53 zone, or bring an existing ARN). Path rules for `split`. Sticky sessions for `multi-main`. Idle timeout ≥ 120 s for push (websocket/SSE). |
| ALB internal | Private n8n (VPN or Direct Connect users), no internet exposure |
| CloudFront in front of the ALB | Edge TLS, WAF, Cognito at the edge. The origin is locked with a CloudFront-prefix-list SG plus a secret header. `N8N_PROXY_HOPS=2` (CloudFront + ALB), otherwise 1. |
| No domain | ALB DNS name over HTTP: allowed only for `nano` or `dev`, with a warning |

n8n must know its public URL: `N8N_HOST`, `N8N_PROTOCOL=https`, `N8N_EDITOR_BASE_URL`, and `WEBHOOK_URL` / `N8N_WEBHOOK_URL` (the latter from 2.30.0; we set both).

### Authentication wrapper (independent of n8n's own user management) {#login-wall}

| Mode | How | Cost / complexity |
|---|---|---|
| `none` | n8n's built-in owner and users login only | — |
| `ip-allowlist` | ALB: security group (every path). CloudFront: WAF IP sets that block other addresses except on the public paths | trivial; on CloudFront a web ACL ($5/month + rules) |
| `alb-cognito` | ALB listener `authenticate-cognito` before forwarding editor paths | **No Lambda.** Recommended default when a login wall is wanted |
| `alb-oidc` | ALB `authenticate-oidc` with any IdP (Entra ID, Okta, Google) | No Lambda |
| `cloudfront-cognito` | CloudFront + Lambda@Edge (`cognito-at-edge` pattern), config baked at synth time, function stack in us-east-1 | Needed when CloudFront/WAF is used anyway, or for a global edge |
| `n8n-sso` | n8n's own OIDC or SAML (`N8N_SSO_*`, env-managed from 2.18.0) | Business/Enterprise. Can be combined with a wrapper |

Cognito can be `create` (user pool, domain, app client, optional MFA, optional federated IdP) or `existing` (pool ID or ARN + client ID + domain).

#### Public paths {#public-paths}

These paths must bypass the wrapper, otherwise external callers break. The list was checked against the routes that n8n 2.48.6 registers without its own session (2026-11-19). Check it again when you move to a new n8n version.

| Path | Caller |
|---|---|
| `/webhook/*` | production webhooks, hosted chat of the Chat Trigger, Slack and Telegram human-in-the-loop replies |
| `/webhook-waiting/*`, `/form-waiting/*` | resume URLs of Wait nodes and waiting forms |
| `/form/*` | production forms (the pages are self-contained, no `/assets` needed) |
| `/mcp/*` | MCP Server Trigger |
| `/mcp-server/*`, `/mcp-oauth/*`, `/.well-known/oauth-*` | n8n's instance-level MCP server and the OAuth endpoints its clients use (n8n checks its own tokens) |
| `/rest/binary-data/signed` | signed links to binary data that workflows hand to callers |
| `/rest/oauth2-credential/client-metadata.json` | OAuth client metadata document, fetched by authorization servers |
| `/healthz*` | liveness and readiness |

`/rest/oauth2-credential/callback` must stay behind the wrapper, because the user's browser carries the cookie. `/webhook-test/*`, `/form-test/*` and `/mcp-test/*` stay protected, as do the rest of `/rest/*` and the editor. The public API (`/api/v1/*`, API key) is not opened by default; add it to `auth.public_paths` when scripts call it from outside. The paths assume the default `N8N_ENDPOINT_*` names.

### Cognito at the edge (`cloudfront-cognito`)

- A **viewer-request Lambda@Edge** function (Node.js 22, no dependencies) guards the default CloudFront behavior. Each public path gets its own behavior **without** the function, so webhook traffic passes and pays for no invocation.
- **No secret anywhere:** the app client is public, and the function runs the OAuth code flow with PKCE. Callback `/_auth/callback`, sign-out `/_auth/signout`. The ID token sits in an HttpOnly, Secure, SameSite=Lax cookie; the function checks its RS256 signature against the pool's JWKS, its issuer, audience, `token_use` and expiry on every request, and does not pass it on to n8n.
- **Configuration:** Lambda@Edge has no environment variables. The domain, paths and session length are written next to the code at synth time. The user pool and client are created in the deployment's region, after the us-east-1 stack, so the `<name>-n8n` stack writes their IDs to the SSM parameter `/n8n-on-aws/<name>/edge-auth` in us-east-1 (custom resource), and the function reads it once per cold start. Until then it answers 503 and retries.
- **Session:** the ID token lives `min(session_hours, 24)` hours (Cognito's maximum). When it expires, a page load goes back through Cognito (silent while the Cognito session lasts) and an API call gets 401, so the editor asks to reload. There is no refresh token.
- **Where it reports:** Lambda@Edge writes metrics and logs in the region of the regional edge cache that served the request, as `us-east-1.<name>-edge-auth`. Users near Paris were served from eu-central-1 and eu-west-2, not eu-west-3. The dashboard graphs the cache regions of the deployment's continent; there is no alarm, because CloudWatch alarms cannot read another region. CloudFront's own `LambdaExecutionError` metrics only exist once an error has happened.
- **Measured on 2026-11-19:** editor pages redirect to the Cognito hosted UI with PKCE, API calls get 401, the public paths reach n8n, `/metrics` answers 404, and Cognito accepts the request. Signing in was not tested (no user was created).
- **Teardown:** AWS deletes Lambda@Edge replicas hours after the distribution stops using them, so the function is retained by `destroy`; `n8n-on-aws cleanup` deletes it later, with its log groups `/aws/lambda/us-east-1.<name>-edge-auth` in every region.
- **Teardown of the rest:** `destroy` stops with a hint when the managed database has deletion protection outside `environment: dev`, rather than disabling it. `cleanup` deletes the log groups that start with a stack name (`<name>-network-`, `<name>-n8n-`, ...) or `/aws/lambda/<name>-`, in the deployment region, us-east-1 and the backup copy region, and on EKS `/aws/containerinsights/<name>/`. It deletes the ACM validation CNAMEs (value ending in `acm-validations.aws.`) under the domain, only when `ingress.certificate.kind` is `create`. `cleanup --purge` also deletes the retained encryption key secret and the database snapshots, after listing them and asking.

### AWS WAF (ALB and CloudFront)

One builder (`cdk/waf.py`) makes the web ACL for both scopes. A CloudFront web ACL must be in us-east-1: it goes in the `<name>-edge` stack, or in `<name>-n8n` when the deployment is in us-east-1. Rules, in priority order:

1. `HideMetrics` when n8n serves `/metrics`: blocks paths starting with `/metrics` after **lowercasing**, which closes the `/METRICS` gap of the case-sensitive ALB and CloudFront rules.
2. `AllowList` (`auth.mode: ip-allowlist` on CloudFront): blocks requests whose source is not in `ingress.allowed_cidrs` (one IP set per address family), except on `PUBLIC_PATHS` plus `auth.public_paths`, so webhook callers keep working. On the ALB, the allow-list stays a security group and covers every path.
3. `RateLimit`, `AWSManagedRulesCommonRuleSet` (body size only counted, since webhooks carry large bodies) and `AWSManagedRulesKnownBadInputsRuleSet` with `waf.kind: managed`.

An existing web ACL is attached as is (`T6` checks that a CloudFront one has the `global` scope, and refuses `ip-allowlist` with it). The dashboard shows allowed and blocked requests, and blocks per rule.

### Network

| Option | Notes |
|---|---|
| `create` | 2–3 AZs, public and private subnets, `nat: none \| single \| per-az`, VPC endpoints (S3 gateway always; ECR, Logs, Secrets Manager, STS optional) |
| `existing` | VPC ID + private subnet IDs (+ public subnet IDs if internet-facing). Optional existing SGs. Lookup by tags also supported. |
| `nat: none` | Possible only if n8n needs no internet egress, which is rare for n8n. Allowed with a warning. |

### Secrets and keys

- `N8N_ENCRYPTION_KEY`: generated into Secrets Manager with **RemovalPolicy RETAIN**, or `existing` (to migrate an install). Injected into every role. Losing it makes every credential unreadable.
- License activation key: `existing` secret only (never inline in YAML).
- DB credentials: generated by RDS (managed secret) or `existing`. Runner auth token: generated.
- Optional customer-managed KMS key (`existing` ARN or `create`) for RDS, ElastiCache, S3, Logs, Secrets.

### Observability and operations

CloudWatch Logs retention, Container Insights, n8n `/metrics` (`N8N_METRICS=true`) scraped by CloudWatch agent or AMP, alarms (5xx, CPU, queue depth, DB ACU or CPU) to an SNS email, AWS Backup plan for DB and EFS, and execution pruning (`EXECUTIONS_DATA_MAX_AGE`, `EXECUTIONS_DATA_PRUNE_MAX_COUNT`).

## License-gated features (self-hosted) {#license-gated-features}

This table is a summary. The [licensing workbook](/licensing-workbook) holds the full table, the registered community edition, the community usage boundaries and the enforcement rules.

| Feature | Community | Business | Enterprise |
|---|---|---|---|
| Queue mode, workers, webhook processors | ✓ | ✓ | ✓ |
| External binary or execution data (S3) | — | ✓ | ✓ |
| SSO (OIDC, SAML) | — | ✓ | ✓ |
| Multi-main | — | — | ✓ |
| Workers view in UI | — | — | ✓ |

## Validation rules (the rule engine) {#validation-rules}

Hard errors:

1. `topology ∈ {queue, split, multi-main}` ⇒ `database.kind ≠ sqlite` and `queue.kind ≠ none`.
2. `topology = single` ⇒ `queue.kind = none` (warn and ignore otherwise), `main.replicas = 1`.
3. `topology = multi-main` ⇒ `license.edition = enterprise` and `main.replicas ≥ 2`. Enables ALB stickiness.
4. `binary_data.mode = s3` or `execution_data.mode = s3` or `auth.mode = n8n-sso` ⇒ `license.edition ∈ {business, enterprise}`.
5. `license.edition` paid ⇒ `license.activation_key` or `license.certificate` set (see the [licensing workbook](/licensing-workbook)).
6. `database.kind = sqlite` or `binary_data.mode = filesystem` ⇒ `topology = single` and EFS is provisioned.
7. `runtime.platform = eks` ⇒ `ingress.domain` set (the ALB hostname is not known at synth time).
8. `auth.mode ∈ {alb-cognito, alb-oidc, cloudfront-cognito}` ⇒ HTTPS (domain + certificate).
9. `auth.mode = cloudfront-cognito` ⇒ `ingress.kind = cloudfront`; `auth.mode ∈ {alb-cognito, alb-oidc}` ⇒ an ALB exists (`kind = alb` or CloudFront `origin: alb`).
10. Every `existing` reference must be fully specified (for example, an existing VPC needs private subnets).
11. `network.vpc` existing + `database` create ⇒ ≥ 2 private subnets in distinct AZs.
12. Fargate CPU and memory pairs must be valid.

Warnings:

- `n8n.version: latest` or `stable` (pin for production). The runners image is always derived from the same version.
- `ingress.domain` missing → plain HTTP.
- `fargate-spot` on main.
- `nat: none`.
- `database.deletion_protection: false` in an `environment: production`.
- `workers.concurrency < 5` (n8n advice).
- Estimated DB connections (pool × tasks) above 80 % of the instance class limit.

## Questions settled by measurement {#settled}

Five questions were open when this note was drafted. Four are closed, and one is decided without a test.

1. **ElastiCache Serverless with BullMQ in n8n** works. The endpoint is a proxy that n8n reaches with a plain client, and the queue prefix is `{n8n}` so that every key of a queue hashes to the same slot. The `queue-workers` and `eks-new-cluster` samples were smoke-tested on it.
2. **Binary data defaults in 2.x** are explicit in the generated configuration. n8n defaults to `filesystem` outside queue mode, so the tool always sets the mode. `N8N_AVAILABLE_BINARY_DATA_MODES` is no longer set, because n8n marks it safe to remove.
3. **Public paths** come from the routes that n8n 2.48.6 registers without a session (the table above). Re-check them when you pin a new major or minor version.
4. **Aurora scale to zero** saves nothing while n8n runs, because n8n keeps a connection open and pings the database every 2 seconds (finding `F3`). Use `min_acu: 0` only with an office-hours schedule.
5. **Server-sent events behind CloudFront** are not supported. The tool relies on n8n's default push backend, websockets, and never sets `N8N_PUSH_BACKEND`. Setting it to `sse` in `n8n.env` is untested.

## Workflow role {#workflow-role}

Workflows reach AWS services such as Amazon Bedrock without stored access keys through n8n's "AWS (Assume Role)" credential with "Use System Credentials". The answers below come from [n8n's AWS credentials page](https://docs.n8n.io/integrations/builtin/credentials/aws/) and from the credential's source (`AwsAssumeRole.credentials.ts` on the `master` branch), read on 2026-11-30. The deployments pin n8n 2.37.1 in the samples; `N8N_AWS_SYSTEM_CREDENTIALS_SDK_SOURCES` exists from 2.29.0, so the sources below apply to the pinned version.

1. **Nodes.** The page lists the same 17 nodes for AWS (IAM) and for AWS (Assume Role), among them AWS Bedrock Chat Model, Embeddings AWS Bedrock, AWS S3, AWS SQS, AWS SNS and AWS Lambda. A role-based credential works wherever an access-key credential does.
2. **Edition.** Neither the page nor the credential source mentions a paid edition. The only gate is the variable `N8N_AWS_SYSTEM_CREDENTIALS_ACCESS_ENABLED=true`, set on every n8n process. It is for self-hosted n8n and absent from n8n Cloud.
3. **External ID is a required field.** The credential asks for an external ID and refuses an empty one. A role whose trust policy has no external ID condition accepts any value, so the guide tells users to type any string. An external ID would add no protection inside one deployment.
4. **Pod Identity.** The page lists EKS Pod Identity as a source, detected through `AWS_CONTAINER_CREDENTIALS_FULL_URI`, and the SDK resolves it since 2.29.0. Community reports say the opposite: that n8n reads `AWS_CONTAINER_AUTHORIZATION_TOKEN`, while Pod Identity sets `AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE`. No smoke test confirms it with the tool's EKS deployment, so the workflow role stays `C1` on EKS until one does.
5. **Order of sources.** Environment variables come before IRSA, Pod Identity, the ECS task role and the EC2 instance profile. A stray `AWS_ACCESS_KEY_ID` in `n8n.env` hides the task role.
6. **Bedrock through a VPC endpoint.** The credential has an optional Bedrock Runtime endpoint field for PrivateLink. The `bedrock-runtime` entry of `network.vpc.endpoints` creates the interface endpoint; the private DNS of the endpoint makes the default hostname resolve to it.
