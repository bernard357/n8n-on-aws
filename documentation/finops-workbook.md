---
title: FinOps posture
description: "How the tool keeps costs visible and frugal: defaults, cost cliffs, the monthly estimate and the guardrails."
---

# FinOps posture

This note answers one question: how does the tool keep the cost of an n8n deployment visible and low? It decided to show a monthly estimate in the plan, to default to the cheapest choice that works, and to make every expensive choice explicit.

Read it to see where the money goes, why `nano` costs about $4 and `split-webhooks` about $993, and which findings with an `F` code you can expect.

## Principles

1. **Frugal by default, scale by declaration.** Defaults are Graviton (arm64), Fargate, serverless data services, a single NAT or none, short log retention, and S3 lifecycle rules. Anything more expensive is opt-in or comes from a larger `profile`.
2. **Cost is part of the plan.** `n8n-on-aws plan` and `deploy --dry-run` print a monthly estimate per component (fixed floor + usage-driven part), from the AWS Price List API, cached. They also print the delta when an option changes.
3. **Warn on the cost cliffs.** These are the choices that add a fixed monthly floor whatever the traffic ([cost cliffs](#cost-cliffs)).
4. **Tag everything for allocation.** `n8n-on-aws:deployment`, `n8n-on-aws:component` (ingress, compute, database, queue, storage, network, edge, observability), `n8n-on-aws:environment`, plus user tags. The `plan` output reminds users to activate them as cost allocation tags.
5. **Guardrails in the account.** Optional AWS Budget per deployment with email alerts at 80 % and 100 %, and optional Cost Anomaly Detection monitor on the deployment tag.
6. **Pay for idle only when asked.** Office-hours schedules for non-production environments scale ECS services to zero at night. Aurora Serverless can go to 0 ACU, but only while every n8n service is stopped, because n8n keeps a connection open. Spot is used where interruption is harmless (workers).
7. **Fargate first, EC2 hosts when it pays.** `runtime.ecs.capacity: ec2` runs the same tasks on an Auto Scaling group: cheaper per vCPU when hosts are well packed and the load is steady, and covered by Savings Plans or Reserved Instances. Its floor is `ec2.min` hosts around the clock, even with office hours. `plan` compares both for the same tasks (`F9`), at on-demand prices.

## Two ingress paths, two audiences

| | `ingress.kind: cloudfront` (edge) | `ingress.kind: alb` |
|---|---|---|
| Audience | Small teams, cost-sensitive | AWS practitioners, private and enterprise networks |
| Fixed floor | ~$0 (CloudFront free tier: 1 TB and 10M requests a month) + Lambda@Edge per request | ALB ~$16–20/month + LCUs |
| Login wall | `cloudfront-cognito` (Lambda@Edge on editor requests only, ~$0.60 per million plus duration; webhooks bypass it; `F7`) | `alb-cognito`, `alb-oidc` (built in, no Lambda) |
| WAF | optional, at the edge (web ACL in us-east-1; also carries the IP allow-list) | optional, on the ALB |
| WAF cost | $5/month per web ACL + $1/month per rule + $0.60 per million requests (`F8`) | same |
| Private (internal) n8n | no | yes (`public: false`) |
| Topologies | origin `task`: single main (with or without workers). Origin `alb`: any | any |

**CloudFront origin choices**

- `origin: task`: the main Fargate task gets a public IP in a public subnet. Its security group admits only the CloudFront origin-facing managed prefix list. An EventBridge rule plus a small Lambda keeps an `origin.<domain>` DNS record pointed at the task's current IP. **No ALB and no NAT gateway**, which is the cheapest path. Limits: one main replica, and a short outage on task replacement. CloudFront-to-origin TLS would need a certificate on the task, so the hop is plain HTTP, restricted to CloudFront's address ranges, with the info finding `T8`. The tool does not encrypt this hop, and `origin: alb` does not either: it keeps the hop inside your VPC, behind a VPC origin, but still uses HTTP on port 80.
- `origin: alb`: CloudFront in front of the ALB, used for WAF/edge or global users at any scale. The ALB is internal, behind a CloudFront VPC origin.

## Cost cliffs {#cost-cliffs}

| Choice | Floor | Frugal alternative |
|---|---|---|
| NAT gateway | ~$35/month each + $0.048/GB | `nat: none` with public-IP tasks (security group locked down), `nat: instance` (t4g.nano NAT instance, ~$4) |
| `nat: per-az` (3 AZs) | ~$105/month | `single` outside production |
| ALB | ~$18/month | CloudFront `origin: task` |
| Interface VPC endpoints | ~$8/month each per AZ | gateway endpoint for S3 (free), NAT for the rest |
| Public IPv4 | ~$3.6/month per task or EIP | IPv6/dual-stack later |
| Aurora provisioned `db.r7g.large` × 2 | ~$400/month | Aurora Serverless v2, or RDS `db.t4g.micro` (~$13) for small teams |
| Aurora Serverless v2, min 0.5 ACU | ~$45/month | `min_acu: 0` (scale to zero, cold start), RDS t4g |
| ElastiCache node `cache.r7g.large` | ~$170/month per node | ElastiCache Serverless Valkey (pay per GB-hour and ECPU), `cache.t4g.micro` |
| Container Insights (enhanced) | per metric | off by default |
| CloudWatch dashboard | first 3 per account free, then $3/month | `dashboard.enabled: false` (default on `nano`) |
| CloudWatch overview dashboard (`overview --deploy`) | one more dashboard: $3/month beyond the first 3 per account (`F10`) | `overview --delete` when not needed |
| CloudWatch alarms | $0.10/month each (about 5 to 12 per deployment) | always on: they are the operator's first signal |
| CloudFront `price_class: all` | higher per-GB rates | `100` (NA + EU) |
| Log retention "never expire" | grows forever | 30 days default |
| S3 without lifecycle | grows forever | `binary_expiry_days`, `exchange.expiry_days` |

Table: fixed monthly floors in USD, eu-west-1 list prices, indicative. They justify the defaults. The figures of `plan --cost` come from the dated price table described below, and the samples are priced in us-east-1.

## Grammar additions {#grammar}

```yaml
finops:
  budget:
    monthly_usd: float?            # creates an AWS Budget scoped to the deployment tag
    alert_emails: [email] = []
  anomaly_detection: bool = false
  schedule:                        # non-production only
    kind: always-on | office-hours = always-on
    timezone: str = UTC
    weekdays: "MON-FRI"
    start: "08:00"
    stop: "19:00"
  max_monthly_usd: float?          # plan fails if the estimate exceeds it (CI guard)

network:
  vpc:
    nat: none | instance | single | per-az

ingress:
  kind: cloudfront | alb           # default: cloudfront for nano/small, alb for medium+
  cloudfront:
    origin: task | alb
```

Rules:

- `finops.schedule.kind = office-hours` with `environment: production` → error.
- `ingress.cloudfront.origin = task` → `topology ∈ {single, queue}` and `main.replicas = 1`.
- `nat: none` → tasks get public IPs in public subnets. The paid-license egress rule L9 is then satisfied.
- Estimate > `finops.max_monthly_usd` → `plan` exits non-zero.

## The estimate (`plan --cost`) {#estimate}

`plan` prints a one-line monthly estimate, and `plan --cost` details it per component (compute, network, ingress, edge, database, queue, storage, security, observability), in two columns:

- **fixed**: what the deployment costs at its minimum size with no traffic (tasks at `min`, Aurora at its floor, NAT, ALB, public IPv4, ElastiCache Serverless minimum, secrets, dashboard and alarms);
- **usage**: what follows the traffic assumptions of `finops.usage` (profile defaults when unset): requests, data out, data stored, logs, average ACU and workers above their minimum.

Prices come from `src/n8n_on_aws/finops/prices.json`, refreshed from the AWS Price List API by `make prices` (on-demand, USD, dated). `plan` itself makes no AWS call. Regions without a table are priced as us-east-1 with a note, and so are classes missing from the table. Global list prices (WAF, Lambda@Edge, CloudFront, CloudWatch dashboards, alarms and metrics) are constants in `estimate.py`. Modelling choices, each printed with the estimate:

- Fargate Spot is priced 70% below on-demand; Spot workers keep one on-demand task first.
- Aurora with `min_acu: 0` is priced at 0.5 ACU while n8n runs (it never pauses then, finding `F3`), and for the office hours only when a schedule stops n8n.
- ElastiCache Serverless costs its 100 MB minimum plus about 7 million ECPUs a month of n8n's idle polling (measured); Redis OSS is priced as Valkey × 1.49 (serverless) or × 1.25 (nodes).
- 20% of data out goes through the NAT; 30% of requests reach the editor (Lambda@Edge).
- One million Aurora I/O a month per GB stored; LCUs from 25 new connections a second.
- Free tiers are shown as notes, except CloudFront's 1 TB and 10 million requests, which are always deducted. Taxes, support plans, credits and Savings Plans are not included.

`finops.max_monthly_usd` turns the estimate into a guard: `plan` exits 1 and `deploy` refuses to run when the total is above it, with an `F2` error.

| Sample | Fixed | Total |
|---|---:|---:|
| `nano` (office hours, SQLite, Spot) | 4 | 4 |
| `minimal` | 69 | 72 |
| `small-team` | 81 | 84 |
| `existing-landing-zone` | 86 | 92 |
| `queue-workers` | 174 | 187 |
| `eks-new-cluster` | 174 | 186 |
| `split-webhooks` | 910 | 993 |
| `enterprise-ha` | 1,422 | 1,758 |

Table: monthly cost in USD from `plan --cost --set aws.region=us-east-1`, prices of 2026-11-19, default assumptions of each profile.

## Decisions and follow-ups {#follow-ups}

1. The hop from CloudFront to the origin is plain HTTP, restricted to the CloudFront prefix list, with `origin: task` and with `origin: alb`. The tool does not encrypt it for now. A Caddy sidecar with a Let's Encrypt certificate was considered and dropped, because it adds memory to a small task and a certificate to renew, and nobody asked for it.
2. The estimator reads a dated price table that `make prices` refreshes from the AWS Price List API. This is done.
3. How n8n starts after an ECS schedule scaled it to zero is tracked in [issue 23](https://github.com/bernard357/n8n-on-aws/issues/23).
4. CloudWatch Application Signals was measured and is not worth a default. See [Application Signals](/application-signals-workbook).
