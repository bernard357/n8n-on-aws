---
title: Configuration reference
description: Every key of n8n.yaml with its type, default, allowed values and an example, grouped by section.
---

# Configuration reference

An `n8n.yaml` file describes one deployment. This page lists every key of the file, grouped by section, with its type, default and allowed values. It is checked against the [JSON Schema](https://github.com/bernard357/n8n-on-aws/blob/main/schema/n8n-on-aws.v1.json) by a test, so that it cannot drift from the models.

Read the [concepts](/concepts) page first if a word is new. The reasoning behind the grammar is in the [configuration design note](/configuration-design-workbook), and the [shapes](/shapes) page shows complete files.

## How to read the tables {#how-to-read}

- A key is written with its full path, for example `database.min_acu`.
- A resource that you may create or reuse has a `kind` key. The keys that follow belong to one kind, and the Notes column names it. A key of another kind is an error.
- A secret is never written in the file. Where a key takes a secret, you give `{secret: <name-or-arn>}` or `{secret: <name>, key: <json-key>}`.
- Values resolve in this order, from the weakest to the strongest: built-in defaults, the profile, the file, and `--set key=value` on the command line. `plan` shows where each value comes from.
- A default marked "from the profile" depends on the size you pick. See [Profiles](#profiles).

## Profiles {#profiles}

A profile only sets defaults. Any key you write wins.

| | `nano` | `small` (default) | `medium` | `large` | `xlarge` |
|---|---|---|---|---|---|
| topology | single | single | queue | split | multi-main |
| main (vCPU / GiB) | 0.5 / 1 | 0.5 / 2 | 1 / 2 | 1 / 2 | 2 / 4 × 2 |
| webhook | — | — | — | 1..4 × 0.5 / 2 | 2..10 × 1 / 2 |
| workers | — | — | 1..4 × 1 / 2 | 2..10 × 1 / 2 | 4..40 × 2 / 4 |
| database | sqlite (EFS) | aurora-serverless 0.5–2 ACU | aurora-serverless 0.5–8 | aurora-serverless 2–16, 1 reader | aurora r7g.large × 2 |
| queue | none | none | elasticache-serverless | elasticache-serverless | elasticache r7g, 1 replica |
| ingress | cloudfront (origin task) | cloudfront (origin task) | alb | alb | alb |
| nat | none | none | single | per-az | per-az |
| capacity | fargate-spot | fargate | fargate (workers spot) | fargate (workers spot) | fargate |
| monthly cost | $10 | $72 | $186 | $606 | $1,490 |

Table: monthly cost in USD of each profile with its defaults, from `plan --cost` in us-east-1 with the prices of 2026-11-19. Run `plan --cost` for the figures of your own file and region.

Memory is sized for n8n and its task runner sidecar, which share the task: a smaller task is killed for memory (exit 137) and restarts in a loop. `T22` warns under 1 GiB.

## Top level {#top-level}

The keys at the root of the file.

```yaml
apiVersion: n8n-on-aws/v1
name: n8n-demo
profile: small
environment: dev
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `apiVersion` | string |  | `n8n-on-aws/v1` | Always `n8n-on-aws/v1`. |
| `name` | string |  | pattern `^[a-z][a-z0-9-]{1,24}$` | Prefix of every stack and resource. Lowercase letters, digits and hyphens, 2 to 25 characters, starting with a letter. |
| `profile` | string | `small` | `nano`, `small`, `medium`, `large`, `xlarge` | A t-shirt size that sets defaults. Any key you write wins over the profile. See [Profiles](#profiles). |
| `environment` | string | `production` | `dev`, `staging`, `production` | `production` turns deletion protection on and rejects office-hours schedules. `dev` lets `destroy` delete the data. |

## `aws` {#aws}

Account, region, tags and the encryption key of the data services.

```yaml
aws:
  region: eu-west-3
  tags: {team: automation}
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `aws` | object |  |  |  |
| `aws.account` | string or null |  |  | 12 digits. Defaults to the account of the current credentials. |
| `aws.region` | string or null |  |  | Defaults to the region of the current credentials. |
| `aws.tags` | map |  |  | Tags added to every resource. |
| `aws.permissions_boundary` | string or null |  |  | ARN of a permissions boundary applied to every IAM role the tool creates. |
| `aws.kms_key` | object |  |  | Encryption at rest for the data services. |
| `aws.kms_key.kind` | string |  | `existing`, `create`, `aws-managed` |  |
| `aws.kms_key.arn` | string |  | pattern `^arn:aws[a-z-]*:kms:` | Kind `existing`. ARN of your key. |
| `aws.workflow_role` | object |  |  | A role that workflows can assume for AWS calls, ECS only. See [what n8n can reach](/n8n-workbook#aws-services); every n8n user who can create credentials can use it (`T23`). |
| `aws.workflow_role.kind` | string |  | `none`, `existing`, `create` |  |
| `aws.workflow_role.role_arn` | string |  | pattern `^arn:aws[a-z-]*:iam::\d{12}:role/` | Kind `existing`. ARN of a role that you created and that trusts the n8n task role. |
| `aws.workflow_role.managed_policies` | list of string |  |  | Kind `create`. ARNs of IAM managed policies attached to the created role. With none, the role has no permission. |

## `n8n` {#n8n}

The n8n version, edition, runners and execution settings. The edition and its usage declaration are explained in [licensing](/licensing-workbook).

```yaml
n8n:
  version: "2.37.1"
  license:
    edition: community
    usage: {purpose: internal-business, accept_sustainable_use_license: true}
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `n8n` | object |  |  |  |
| `n8n.version` | string | `stable` |  | Pin a release such as `2.37.1`. A moving tag such as `stable` raises `T14`. The runners image uses the same tag. |
| `n8n.image` | string | `docker.n8n.io/n8nio/n8n` |  | The n8n image. |
| `n8n.timezone` | string | `UTC` |  | Sets `GENERIC_TIMEZONE`. |
| `n8n.license` | object |  |  | The n8n edition and its proof. See [licensing](/licensing-workbook). |
| `n8n.license.edition` | string | `community` | `community`, `registered-community`, `business`, `enterprise` | `registered-community`, `business` and `enterprise` are rejected without a key (`L6`); community editions need a usage declaration (`L1`). |
| `n8n.license.activation_key` | object or null |  |  | Secrets Manager reference to the activation key. Needed for paid editions, unless you use a certificate. |
| `n8n.license.activation_key.secret` | string |  |  | Secret name or ARN |
| `n8n.license.activation_key.key` | string or null |  |  | JSON key inside the secret |
| `n8n.license.certificate` | object or null |  |  | Secrets Manager reference to an offline license (`N8N_LICENSE_CERT`) for air-gapped installs. Never together with an activation key. |
| `n8n.license.certificate.secret` | string |  |  | Secret name or ARN |
| `n8n.license.certificate.key` | string or null |  |  | JSON key inside the secret |
| `n8n.license.usage` | object or null |  |  | The usage declaration that community editions need. |
| `n8n.license.usage.purpose` | string |  | `internal-business`, `personal`, `non-commercial`, `service-for-third-parties`, `embedded-editor` | `service-for-third-parties` and `embedded-editor` are outside the Sustainable Use License (`L2`). |
| `n8n.license.usage.accept_sustainable_use_license` | boolean | `false` |  | Must be `true` for community editions (`L1`). |
| `n8n.license.usage.employees` | integer or null |  |  | Used to warn when the Business plan is too small for the company (`L5`). |
| `n8n.encryption_key` | object |  |  | The key n8n uses to encrypt stored credentials. Generated keys live in Secrets Manager and are retained on delete. |
| `n8n.encryption_key.kind` | string |  | `existing`, `generate` |  |
| `n8n.encryption_key.secret` | string |  |  | Kind `existing`. Name or ARN of the secret, for `kind: existing`. |
| `n8n.runners` | object |  |  | Task runners run the Code node outside the n8n process. |
| `n8n.runners.mode` | string | `external` | `external`, `internal` | `internal` is deprecated in n8n 2.x. |
| `n8n.runners.image` | string | `n8nio/runners` |  | The runners image, pinned to the same tag as n8n. |
| `n8n.runners.max_concurrency` | integer | `5` | ≥ 1 | Tasks one runner executes at a time. |
| `n8n.executions` | object |  |  |  |
| `n8n.executions.timeout_seconds` | integer | `-1` | ≥ -1 | `-1` means no timeout. |
| `n8n.executions.max_age_hours` | integer | `336` | ≥ 1 | Executions older than this are pruned. 336 hours is 14 days. |
| `n8n.executions.max_count` | integer | `10000` | ≥ 0 | Executions kept before pruning. |
| `n8n.executions.save_on_success` | string | `all` | `all`, `none` | Whether successful executions are saved. |
| `n8n.executions.offload_manual_to_workers` | boolean | `true` |  | Queue topologies only. Without it, main also needs a runner for manual runs. |
| `n8n.public_api` | boolean | `true` |  | Serves the n8n public API. |
| `n8n.metrics` | boolean | `false` |  | Turns on `/metrics`. The ingress answers 404 on that path. |
| `n8n.telemetry` | boolean | `false` |  | Sets `N8N_DIAGNOSTICS_ENABLED`. n8n turns it on by default; the tool turns it off. |
| `n8n.env` | map |  |  | Raw n8n variables, set after the generated ones. Overriding a generated variable raises `P1`. |
| `n8n.secret_env` | map |  |  | Variables read from Secrets Manager. |

## `topology` {#topology}

Which n8n processes run, and how big and how many they are. Sizes default from the profile.

```yaml
topology:
  mode: queue
  workers: {min: 1, max: 4, cpu: 1024, memory: 2048, spot: true}
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `topology` | object |  |  |  |
| `topology.mode` | string | `single` | `single`, `queue`, `split`, `multi-main` | Set by the profile. See [concepts](/concepts#topologies). |
| `topology.main` | object |  |  | The main process: editor, API, triggers. |
| `topology.main.replicas` | integer | `1` | ≥ 1, ≤ 10 | 1, except with `multi-main` (2 or more). |
| `topology.main.cpu` | integer | `512` |  | CPU units: 1024 is one vCPU. |
| `topology.main.memory` | integer | `2048` |  | MiB. Under 1024 raises `T22`. |
| `topology.webhook` | object |  |  | Webhook processors, for `split` and `multi-main`. |
| `topology.webhook.min` | integer | `1` | ≥ 1 |  |
| `topology.webhook.max` | integer | `4` | ≥ 1 |  |
| `topology.webhook.cpu` | integer | `512` |  |  |
| `topology.webhook.memory` | integer | `2048` |  |  |
| `topology.webhook.scale_on_cpu` | integer | `60` | ≥ 10, ≤ 95 | CPU percentage that triggers scaling. |
| `topology.workers` | object |  |  | Workers, for every queue topology. |
| `topology.workers.min` | integer | `1` | ≥ 0 |  |
| `topology.workers.max` | integer | `4` | ≥ 1 |  |
| `topology.workers.cpu` | integer | `1024` |  |  |
| `topology.workers.memory` | integer | `2048` |  |  |
| `topology.workers.concurrency` | integer | `10` | ≥ 1, ≤ 100 | Jobs per worker. Under 5 raises `T15`. |
| `topology.workers.scale_on` | string | `queue-depth` | `queue-depth`, `cpu` | `queue-depth` scales on waiting jobs and works from zero workers; `cpu` cannot (`T16`). |
| `topology.workers.target` | integer | `20` | ≥ 1 | Waiting jobs for a faster scale-out, or a CPU percentage. |
| `topology.workers.scale_in_minutes` | integer | `5` | ≥ 1, ≤ 60 | Minutes during which the jobs in flight must fit on one worker less before a scale-in. |
| `topology.workers.spot` | boolean | `false` |  | Run workers on Fargate Spot or Spot hosts. The profiles turn it on for `medium` and `large`. |

## `runtime` {#runtime}

Whether the processes run on ECS or on EKS, and on which capacity. The EKS options are explained in the [EKS guide](/guides/eks).

```yaml
runtime:
  platform: ecs
  ecs:
    capacity: fargate-spot
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `runtime` | object |  |  |  |
| `runtime.platform` | string | `ecs` | `ecs`, `eks` | `ecs` runs ECS services; `eks` runs the official Helm chart. |
| `runtime.ecs` | object |  |  |  |
| `runtime.ecs.cluster` | object |  |  | Create a cluster, or use one that exists. |
| `runtime.ecs.cluster.kind` | string |  | `existing`, `create` |  |
| `runtime.ecs.cluster.name` | string |  |  | Kind `existing`. Name of the existing cluster. |
| `runtime.ecs.capacity` | string | `fargate` | `fargate`, `fargate-spot`, `ec2` | `fargate-spot` on main raises `T15`. `ec2` runs the tasks on Auto Scaling hosts. |
| `runtime.ecs.architecture` | string | `arm64` | `arm64`, `x86_64` | `arm64` is Graviton. |
| `runtime.ecs.ec2` | object |  |  | Hosts for `capacity: ec2`. |
| `runtime.ecs.ec2.instance_types` | list of string |  |  | The first type is the one tasks are sized against; more types diversify Spot. |
| `runtime.ecs.ec2.min` | integer | `1` | ≥ 0 | On-demand hosts that always run. |
| `runtime.ecs.ec2.max` | integer | `4` | ≥ 1 | Ceiling of on-demand hosts. |
| `runtime.ecs.ec2.spot_max` | integer | `4` | ≥ 1 | Ceiling of Spot hosts, used with `topology.workers.spot`. |
| `runtime.ecs.ec2.root_volume_gib` | integer | `30` | ≥ 30, ≤ 1000 | gp3, encrypted. |
| `runtime.ecs.exec` | boolean | `false` |  | ECS Exec. Turning it on later needs new tasks. |
| `runtime.eks` | object |  |  |  |
| `runtime.eks.cluster` | object |  |  |  |
| `runtime.eks.cluster.kind` | string |  | `existing`, `create` | `create` builds a cluster; `existing` looks one up. |
| `runtime.eks.cluster.name` | string |  |  | Kind `existing`. Name of the existing cluster. |
| `runtime.eks.cluster.admin_role_arns` | list of string |  |  | Roles that get an access entry on a created cluster. |
| `runtime.eks.cluster.version` | string | `1.34` | pattern `^1\.\d+$` | Kind `create`. Kubernetes version of a created cluster. |
| `runtime.eks.cluster.compute` | string | `auto` | `auto`, `managed-nodes`, `fargate` | Kind `create`. `auto` is EKS Auto Mode. `fargate` is rejected (`T20`). |
| `runtime.eks.cluster.node_group` | object |  |  | Kind `create`. Managed nodes, for `compute: managed-nodes`. |
| `runtime.eks.cluster.node_group.instance_types` | list of string |  |  |  |
| `runtime.eks.cluster.node_group.min` | integer | `2` | ≥ 0 |  |
| `runtime.eks.cluster.node_group.max` | integer | `6` | ≥ 1 |  |
| `runtime.eks.namespace` | string | `n8n` | pattern `^[a-z0-9]([-a-z0-9]*[a-z0-9])?$` | Namespace of the Helm release. |
| `runtime.eks.chart` | object |  |  | The official n8n Helm chart. |
| `runtime.eks.chart.repository` | string | `oci://ghcr.io/n8n-io/n8n-helm-chart/n8n` |  | An OCI repository. |
| `runtime.eks.chart.version` | string | `1.21.0` |  | Pinned chart version. |
| `runtime.eks.keda` | string | `install` | `install`, `existing`, `none` | KEDA scales workers on the queue. `none` falls back to CPU and raises `C2`. |
| `runtime.eks.load_balancer_controller` | string | `install` | `install`, `existing` | `install` on an existing cluster is rejected (`T21`). |
| `runtime.eks.external_secrets` | string | `install` | `install`, `existing` | External Secrets syncs Secrets Manager into a Kubernetes secret. |

## `network` {#network}

A new VPC, or the VPC you already have.

```yaml
network:
  vpc:
    kind: existing
    id: vpc-0123456789abcdef0
    availability_zones: [eu-west-3a, eu-west-3b]
    private_subnets: [subnet-0aaa, subnet-0bbb]
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `network` | object |  |  |  |
| `network.vpc` | object |  |  |  |
| `network.vpc.kind` | string |  | `existing`, `create` | `create` builds a VPC; `existing` uses yours. |
| `network.vpc.id` | string |  | pattern `^vpc-[0-9a-f]+$` | Kind `existing`. ID of the existing VPC. |
| `network.vpc.availability_zones` | list of string |  |  | Kind `existing`. Same order as the subnets. |
| `network.vpc.private_subnets` | list of string |  |  | Kind `existing`. One per availability zone. |
| `network.vpc.public_subnets` | list of string |  |  | Kind `existing`. Needed when the ingress is public and not CloudFront-only. |
| `network.vpc.cidr` | string | `10.80.0.0/16` | pattern `^\d+\.\d+\.\d+\.\d+/\d+$` | Kind `create`. Address range of a created VPC. |
| `network.vpc.azs` | integer | `2` | `2`, `3` | Kind `create`. Availability zones of a created VPC. |
| `network.vpc.nat` | string | `single` | `none`, `instance`, `single`, `per-az` | Kind `create`. Set by the profile. `none` gives tasks public IPs; `instance` is a NAT instance. |
| `network.vpc.endpoints` | list of string |  | `s3`, `ecr`, `logs`, `secretsmanager`, `sts`, `bedrock-runtime` | Kind `create`. Interface endpoints to create. Each costs about $8 a month per AZ. |

## `ingress` {#ingress}

How users and webhooks reach n8n: CloudFront or a load balancer, the domain, the certificate and the firewall.

```yaml
ingress:
  kind: cloudfront
  domain: n8n.example.com
  hosted_zone: {kind: lookup, name: example.com}
  certificate: {kind: create}
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `ingress` | object |  |  |  |
| `ingress.kind` | string | `cloudfront` | `cloudfront`, `alb` | `cloudfront` for small teams, `alb` from `medium`. |
| `ingress.domain` | string or null |  |  | For example `n8n.example.com`. Without it, the default CloudFront or ALB name is used over HTTP. |
| `ingress.public` | boolean | `true` |  | `false` makes an internal ALB. |
| `ingress.allowed_cidrs` | list of string |  |  | Narrower than `0.0.0.0/0` with `ip-allowlist`. |
| `ingress.hosted_zone` | object |  |  | Route 53 zone of the domain. |
| `ingress.hosted_zone.kind` | string | `none` | `none`, `existing`, `lookup` |  |
| `ingress.hosted_zone.id` | string |  | pattern `^Z[A-Z0-9]+$` | Kind `existing`. Zone ID, for `kind: existing`. |
| `ingress.hosted_zone.name` | string |  |  | Kind `existing`, `lookup`. Zone name. |
| `ingress.certificate` | object |  |  | `create` needs a hosted zone. |
| `ingress.certificate.kind` | string | `none` | `none`, `existing`, `create` |  |
| `ingress.certificate.arn` | string |  | pattern `^arn:aws[a-z-]*:acm:` | Kind `existing`. ARN of the ACM certificate. |
| `ingress.idle_timeout_seconds` | integer | `300` | ≥ 60, ≤ 4000 | Idle timeout of the ALB. Keep it above 120 seconds for push connections. |
| `ingress.cloudfront` | object |  |  |  |
| `ingress.cloudfront.origin` | string | `task` | `task`, `alb` | `task` has no ALB and needs one main replica; `alb` puts CloudFront in front of an internal ALB. |
| `ingress.cloudfront.price_class` | string | `100` | `100`, `200`, `all` | `100` covers North America and Europe. |
| `ingress.cloudfront.waf` | object |  |  | A web ACL of global scope. |
| `ingress.cloudfront.waf.kind` | string |  | `existing`, `managed`, `none` |  |
| `ingress.cloudfront.waf.arn` | string |  | pattern `^arn:aws[a-z-]*:wafv2:` | Kind `existing`. |
| `ingress.cloudfront.waf.rate_limit` | integer | `2000` | ≥ 100 | Kind `managed`. |
| `ingress.waf` | object |  |  | A web ACL on the ALB. |
| `ingress.waf.kind` | string |  | `existing`, `managed`, `none` |  |
| `ingress.waf.arn` | string |  | pattern `^arn:aws[a-z-]*:wafv2:` | Kind `existing`. |
| `ingress.waf.rate_limit` | integer | `2000` | ≥ 100 | Kind `managed`. |

## `auth` {#auth}

The login wall in front of the editor, and n8n's own single sign-on. Choosing a mode is explained in the [login wall guide](/guides/login-wall).

```yaml
auth:
  mode: cloudfront-cognito
  cognito:
    kind: create
    mfa: required
    invite: [ana@example.com]
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `auth` | object |  |  |  |
| `auth.mode` | string | `none` | `none`, `ip-allowlist`, `alb-cognito`, `alb-oidc`, `cloudfront-cognito` | The login wall. See [the login wall guide](/guides/login-wall). |
| `auth.cognito` | object |  |  | For `alb-cognito` and `cloudfront-cognito`. |
| `auth.cognito.kind` | string |  | `existing`, `create` |  |
| `auth.cognito.user_pool_id` | string |  | pattern `^[a-z]{2}(-[a-z]+)+-\d_[A-Za-z0-9]+$` | Kind `existing`. For `kind: existing`. |
| `auth.cognito.client_id` | string |  |  | Kind `existing`. For `kind: existing`. With `cloudfront-cognito`, a client without a secret and `/_auth/callback` as callback. |
| `auth.cognito.domain` | string |  |  | Kind `existing`. A prefix, or the full hosted UI domain. |
| `auth.cognito.mfa` | string | `optional` | `off`, `optional`, `required` | Kind `create`. Multi-factor authentication of a created pool. |
| `auth.cognito.self_signup` | boolean | `false` |  | Kind `create`. Let anyone register. |
| `auth.cognito.invite` | list of string |  |  | Kind `create`. Emails of the first users. |
| `auth.cognito.federation` | object |  |  | Kind `create`. A federated identity provider on a created pool. |
| `auth.cognito.federation.kind` | string |  | `saml`, `oidc`, `none` |  |
| `auth.cognito.federation.metadata_url` | string |  |  | Kind `saml`. |
| `auth.cognito.federation.issuer` | string |  |  | Kind `oidc`. |
| `auth.cognito.federation.client_id` | string |  |  | Kind `oidc`. |
| `auth.cognito.federation.client_secret` | object |  |  | Kind `oidc`. |
| `auth.cognito.federation.client_secret.secret` | string |  |  | Secret name or ARN |
| `auth.cognito.federation.client_secret.key` | string or null |  |  | JSON key inside the secret |
| `auth.oidc` | object or null |  |  | For `alb-oidc`. |
| `auth.oidc.issuer` | string |  |  |  |
| `auth.oidc.authorization_endpoint` | string |  |  |  |
| `auth.oidc.token_endpoint` | string |  |  |  |
| `auth.oidc.user_info_endpoint` | string |  |  |  |
| `auth.oidc.client_id` | string |  |  |  |
| `auth.oidc.client_secret` | object |  |  |  |
| `auth.oidc.client_secret.secret` | string |  |  | Secret name or ARN |
| `auth.oidc.client_secret.key` | string or null |  |  | JSON key inside the secret |
| `auth.oidc.scope` | string | `openid email` |  |  |
| `auth.public_paths` | list of string |  |  | Added to the built-in list of paths that bypass the wall. |
| `auth.session_hours` | integer | `12` | ≥ 1, ≤ 168 | Lifetime of a login session. |
| `auth.n8n_sso` | object |  |  | n8n's own single sign-on. Business or Enterprise edition. |
| `auth.n8n_sso.kind` | string |  | `saml`, `oidc`, `none` |  |
| `auth.n8n_sso.metadata_url` | string |  |  | Kind `saml`. SAML metadata URL. |
| `auth.n8n_sso.role_provisioning` | string | `disabled` | `disabled`, `instance_role`, `instance_and_project_roles` | Kind `saml`, `oidc`. How n8n maps provider roles. |
| `auth.n8n_sso.discovery_endpoint` | string |  |  | Kind `oidc`. OIDC discovery URL. May reuse the created Cognito pool. |
| `auth.n8n_sso.client_id` | string |  |  | Kind `oidc`. |
| `auth.n8n_sso.client_secret` | object |  |  | Kind `oidc`. |
| `auth.n8n_sso.client_secret.secret` | string |  |  | Secret name or ARN |
| `auth.n8n_sso.client_secret.key` | string or null |  |  | JSON key inside the secret |

## `database` {#database}

The PostgreSQL database that holds workflows, credentials and executions. SQLite is only for `single`.

```yaml
database:
  kind: aurora-serverless
  min_acu: 0.5
  max_acu: 4
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `database` | object |  |  |  |
| `database.kind` | string |  | `external`, `rds`, `aurora`, `aurora-serverless`, `sqlite` | Set by the profile. `sqlite` runs on EFS and only fits `single`. |
| `database.host` | string |  |  | Kind `external`. Endpoint of an external database. |
| `database.port` | integer | `5432` |  | Kind `external`. Port of an external database. |
| `database.name` | string | `n8n` |  | Kind `external`. Database name. |
| `database.schema` | string | `public` |  | Kind `external`. PostgreSQL schema. |
| `database.credentials` | object |  |  | Kind `external`. Secrets Manager JSON with `username` and `password`. |
| `database.credentials.secret` | string |  |  | Secret name or ARN |
| `database.credentials.key` | string or null |  |  | JSON key inside the secret |
| `database.ssl` | string | `verify-full` | `disable`, `require`, `verify-full` | Kind `external`. TLS mode of an external database. |
| `database.security_group_id` | string or null |  |  | Kind `external`. The tool adds an ingress rule from the n8n tasks. |
| `database.pool_size` | integer | `4` | ≥ 1 | Kind `external`, `rds`, `aurora`, `aurora-serverless`. Connections per n8n process. |
| `database.engine_version` | string | `17` |  | Kind `rds`, `aurora`, `aurora-serverless`. PostgreSQL major version. |
| `database.backup_retention_days` | integer | `7` | ≥ 1, ≤ 35 | Kind `rds`, `aurora`, `aurora-serverless`. Days of automated backups. |
| `database.deletion_protection` | boolean | `true` |  | Kind `rds`, `aurora`, `aurora-serverless`. Default `false` when `environment: dev`. |
| `database.instance_class` | string | `db.t4g.small` | pattern `^db\.` | Kind `rds`, `aurora`. Instance class of provisioned Aurora or RDS. |
| `database.multi_az` | boolean | `false` |  | Kind `rds`. RDS Multi-AZ. |
| `database.storage_gb` | integer | `20` | ≥ 20 | Kind `rds`. RDS storage. |
| `database.instances` | integer | `2` | ≥ 1, ≤ 16 | Kind `aurora`. Instances of a provisioned cluster. |
| `database.io_optimized` | boolean | `false` |  | Kind `aurora`. Aurora I/O-Optimized storage. |
| `database.min_acu` | number | `0.5` | ≥ 0, ≤ 256 | Kind `aurora-serverless`. `0` allows scale to zero, but n8n keeps a connection open (`F3`). |
| `database.max_acu` | number | `4` | ≥ 1, ≤ 256 | Kind `aurora-serverless`. Ceiling of Aurora capacity units. |
| `database.readers` | integer | `0` | ≥ 0, ≤ 15 | Kind `aurora-serverless`. Reader instances. |

## `queue` {#queue}

The Redis-compatible queue that queue modes use between main and workers.

```yaml
queue:
  kind: elasticache-serverless
  engine: valkey
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `queue` | object |  |  |  |
| `queue.kind` | string |  | `external`, `elasticache`, `elasticache-serverless`, `none` | Set by the topology. Queue modes need one (`T1`). |
| `queue.host` | string |  |  | Kind `external`. Endpoint of an external Redis. |
| `queue.port` | integer | `6379` |  | Kind `external`. Port of an external Redis. |
| `queue.tls` | boolean | `true` |  | Kind `external`. TLS to an external Redis. |
| `queue.auth` | object or null |  |  | Kind `external`. Secrets Manager reference to the Redis password. |
| `queue.auth.secret` | string |  |  | Secret name or ARN |
| `queue.auth.key` | string or null |  |  | JSON key inside the secret |
| `queue.cluster` | boolean | `false` |  | Kind `external`. External Redis in cluster mode. |
| `queue.security_group_id` | string or null |  |  | Kind `external`. The tool adds an ingress rule from the n8n tasks. |
| `queue.key_prefix` | string | `n8n` |  | Kind `external`, `elasticache`, `elasticache-serverless`. `N8N_REDIS_KEY_PREFIX`, for a shared Redis. |
| `queue.engine` | string | `valkey` | `valkey`, `redis` | Kind `elasticache`, `elasticache-serverless`. `valkey` or `redis`. |
| `queue.node_type` | string | `cache.t4g.small` | pattern `^cache\.` | Kind `elasticache`. Node type of `elasticache`. |
| `queue.replicas` | integer | `1` | ≥ 0, ≤ 5 | Kind `elasticache`. Replicas of `elasticache`. |

## `storage` {#storage}

Where binary data and execution data live, and the bucket and file system behind them.

```yaml
storage:
  bucket: {kind: create}
  binary_data: s3
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `storage` | object |  |  |  |
| `storage.bucket` | object |  |  | An S3 bucket for binary data, execution data and exchange. |
| `storage.bucket.kind` | string |  | `existing`, `create`, `none` |  |
| `storage.bucket.name` | string |  | pattern `^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$` | Kind `existing`. Name of an existing bucket. A created bucket derives its name. |
| `storage.bucket.prefix` | string | `""` |  | Kind `existing`. Prefix of n8n data in an existing bucket. |
| `storage.bucket.kms_key_arn` | string or null |  |  | Kind `existing`. Key of an existing bucket. |
| `storage.bucket.binary_expiry_days` | integer or null | `30` |  | Kind `create`. Lifecycle rule on the `workflows/` prefix only. |
| `storage.binary_data` | string or null |  |  | Default `database` in queue modes, `filesystem` in `single`. `s3` needs a paid edition. |
| `storage.execution_data` | string | `database` | `database`, `s3` | `s3` needs a paid edition. |
| `storage.exchange` | object |  |  | A prefix of the bucket for the heavy data of workflows. |
| `storage.exchange.enabled` | boolean | `false` |  |  |
| `storage.exchange.prefix` | string | `exchange/` |  | Prefix of the exchange data. |
| `storage.exchange.expiry_days` | integer or null |  |  | Lifecycle of the exchange prefix. |
| `storage.efs` | string | `auto` | `auto`, `always`, `never` | `auto` creates EFS when SQLite or filesystem data needs it. |

## `observability` {#observability}

Logs, the dashboard and alarms. The [operating guide](/operating) shows what you get.

```yaml
observability:
  log_retention_days: 30
  alarms: {email: [oncall@example.com]}
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `observability` | object |  |  |  |
| `observability.log_level` | string | `info` | `error`, `warn`, `info`, `debug` | n8n log level. |
| `observability.log_retention_days` | integer | `30` | ≥ 0 | Retention of the log groups. |
| `observability.container_insights` | boolean | `false` |  | Per-task and per-pod metrics. Billed per observation. |
| `observability.alarms` | object |  |  |  |
| `observability.alarms.email` | list of string |  |  | Alarms always exist; emails notify. |
| `observability.dashboard` | object |  |  | One CloudWatch dashboard per deployment. |
| `observability.dashboard.enabled` | boolean | `true` |  | Off by default in `nano`. |
| `observability.dashboard.period_minutes` | integer | `5` | `1`, `5`, `15`, `60` | Default metric period of the widgets |
| `observability.dashboard.range` | string | `3h` | pattern `^[1-9]\d*[mhdw]$` | Time range shown when the dashboard opens, e.g. 3h, 7d |
| `observability.prometheus` | string | `none` | `none`, `cloudwatch`, `amp` | `cloudwatch` adds a metrics agent sidecar on main. Ignored on EKS (`C2`). |

## `backup` {#backup}

Daily AWS Backup of the database and files, and the copy to another region. See the [backup and restore guide](/guides/backup-and-restore).

```yaml
backup:
  kind: aws-backup
  retention_days: 14
  cross_region: eu-west-1
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `backup` | object |  |  |  |
| `backup.kind` | string | `none` | `none`, `aws-backup` | `aws-backup` backs up the database and EFS daily. |
| `backup.retention_days` | integer | `35` | ≥ 1 | Days a recovery point is kept. |
| `backup.cross_region` | string or null |  |  | Copy recovery points to another region (`T19`). |

## `finops` {#finops}

Budget, office hours, the cost ceiling and the traffic assumptions of the estimate. See [FinOps](/finops-workbook).

```yaml
finops:
  budget: {monthly_usd: 120, alert_emails: [finance@example.com]}
  max_monthly_usd: 150
```

| Key | Type | Default | Allowed values | Notes |
| --- | --- | --- | --- | --- |
| `finops` | object |  |  |  |
| `finops.budget` | object |  |  | An AWS Budget scoped to the deployment tag. |
| `finops.budget.monthly_usd` | number or null |  |  | Monthly ceiling that triggers alerts at 80% and 100%. |
| `finops.budget.alert_emails` | list of string |  |  | Who receives them. |
| `finops.anomaly_detection` | boolean | `false` |  | A Cost Anomaly Detection monitor on the deployment tag. |
| `finops.schedule` | object |  |  | Stops n8n at night. Not for production (`F1`). |
| `finops.schedule.kind` | string | `always-on` | `always-on`, `office-hours` |  |
| `finops.schedule.timezone` | string | `UTC` |  |  |
| `finops.schedule.weekdays` | string | `MON-FRI` |  | For example `MON-FRI`. |
| `finops.schedule.start` | string | `08:00` | pattern `^([01]\d\|2[0-3]):[0-5]\d$` |  |
| `finops.schedule.stop` | string | `19:00` | pattern `^([01]\d\|2[0-3]):[0-5]\d$` |  |
| `finops.max_monthly_usd` | number or null |  |  | `plan` and `deploy` stop when the estimate is above it (`F2`). |
| `finops.usage` | object |  |  | Traffic assumptions of the estimate. Unset keys use the profile's. |
| `finops.usage.requests_millions` | number or null |  |  | HTTP requests a month, in millions |
| `finops.usage.data_out_gb` | number or null |  |  | GB a month sent to users and by workflows |
| `finops.usage.data_gb` | number or null |  |  | database, bucket or EFS data, in GB |
| `finops.usage.logs_gb` | number or null |  |  | logs ingested a month, GB |
| `finops.usage.average_acu` | number or null |  |  | average Aurora Serverless capacity |
| `finops.usage.average_workers` | number or null |  |  | average running workers (queue modes) |

## Related pages {#related}

- [Concepts](/concepts) explains the words used above.
- [Finding codes](/finding-codes) lists the `S`, `T`, `L`, `F` and `C` codes quoted in the Notes column.
- [Shapes](/shapes) gives eleven complete files.
