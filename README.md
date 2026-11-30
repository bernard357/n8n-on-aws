# n8n-on-aws

**One YAML file, every shade of n8n on AWS.** A configuration-driven CLI that turns a typed,
validated YAML file into AWS CDK (Python) stacks. It covers everything from a single Fargate task to
multi-main HA on ECS or EKS, creates what is missing, and reuses what you already have.

```bash
n8n-on-aws init                                                   # assistant writes n8n.yaml
n8n-on-aws deploy -f fixtures/configuration/minimal.yaml --dry-run
n8n-on-aws deploy -f fixtures/configuration/minimal.yaml
```

> Status: pre-alpha. The configuration model, the rule engine (topology, n8n licensing,
> FinOps) and CDK synthesis on **ECS Fargate**, ECS on EC2 and **EKS** work. About ten shapes
> were smoke-tested on a real account (eu-west-3): `minimal`, the ALB and queue shapes with
> Spot workers, the split topology behind a Cognito login wall, Cognito and WAF at the edge,
> EKS Auto Mode with the official Helm chart, and cross-region backup copies. Multi-main is
> synthesized and tested, not deployed, because it needs an n8n Enterprise license. See the
> [roadmap](#roadmap) and the [shapes](https://bernard357.github.io/n8n-on-aws/shapes).

**Cost.** `nano` is about $4 and `minimal` about $72 a month (`plan --cost` in us-east-1, prices of 2026-11-19). Always run `destroy` and
`cleanup` after a test. `plan --cost` prints the estimate before you deploy.

**Documentation:** <https://bernard357.github.io/n8n-on-aws/>

## Quick start (from source)

```bash
git clone https://github.com/bernard357/n8n-on-aws.git && cd n8n-on-aws
make setup
.venv/bin/n8n-on-aws init                       # questions, then a commented n8n.yaml
.venv/bin/n8n-on-aws plan -f n8n.yaml --cost
.venv/bin/n8n-on-aws validate -f fixtures/configuration/nano.yaml
.venv/bin/n8n-on-aws plan -f fixtures/configuration/queue-workers.yaml --show-env
.venv/bin/n8n-on-aws plan -f fixtures/configuration/queue-workers.yaml --cost
.venv/bin/n8n-on-aws deploy -f fixtures/configuration/enterprise-ha.yaml --dry-run
.venv/bin/n8n-on-aws validate -f fixtures/configuration/minimal.yaml --set topology.mode=multi-main
```

The last command fails on purpose: multi-main needs the n8n Enterprise edition. Every
finding has a stable code (`S` schema, `T` topology, `L` license, `F` FinOps, `C` synthesis, `P` plan), listed in [finding codes](https://bernard357.github.io/n8n-on-aws/finding-codes). The verbs are in the [CLI reference](https://bernard357.github.io/n8n-on-aws/cli-reference). Point your editor at [schema/n8n-on-aws.v1.json](schema/n8n-on-aws.v1.json)
for completion.

## Deploying

You need Node.js (for `npx aws-cdk@2`), AWS credentials, and a bootstrapped account and
region (`npx aws-cdk@2 bootstrap`, plus `us-east-1` when CloudFront needs a certificate).

```bash
.venv/bin/n8n-on-aws diff -f my-n8n.yaml
.venv/bin/n8n-on-aws deploy -f my-n8n.yaml
.venv/bin/n8n-on-aws destroy -f my-n8n.yaml
.venv/bin/n8n-on-aws cleanup -f my-n8n.yaml   # hours later, with cloudfront-cognito
.venv/bin/n8n-on-aws cleanup -f my-n8n.yaml --purge   # also the retained secret and snapshots
```

`destroy` stops with a hint when the managed database has deletion protection and the
environment is not `dev`: set `environment: dev` or `database.deletion_protection: false`,
deploy again, then destroy. `cleanup` deletes the log groups of the stacks and of CDK helper
functions (deployment region, us-east-1 and the backup copy region, plus
`/aws/containerinsights/<name>/` on EKS), the DNS validation record of a certificate the tool
created, and the Lambda@Edge function. It asks first, and without a terminal it needs `--yes`.
`--purge` lists then deletes the encryption key secret and the database snapshots, which
makes backups unreadable.

CDK assets live in the bootstrap stack (`CDKToolkit`). It is not removed by `destroy`.

The deployment is split into stacks: `<name>-network`, `<name>-data`, `<name>-n8n`, and
`<name>-edge` in us-east-1 when needed. The encryption key secret, database snapshots,
the bucket and EFS are retained when stacks are deleted, except with `environment: dev`;
`cleanup --purge` deletes the secret and the snapshots.
After the first deployment, open the URL printed as the `Url` output and create the n8n
owner account.

## Operating

Each deployment gets a CloudWatch dashboard and alarms, and one overview dashboard covers several deployments. See [operating](https://bernard357.github.io/n8n-on-aws/operating).

## Why this exists

Each existing n8n-on-AWS project picks one shade: one Fargate task, one Terraform module, one
Helm chart. This tool describes the deployment in one validated file instead, shows its cost
before anything is created, and rejects combinations that n8n or its license do not allow.
The design notes (deployment options, configuration design, CLI, licensing, FinOps,
Application Signals) are on the [documentation site](https://bernard357.github.io/n8n-on-aws/)
and in [documentation/](documentation).

## Choosing a runtime and a shape

Four runtimes (ECS on Fargate, ECS on EC2, EKS) and eleven sample files, from `nano` at about $4 a month to `enterprise-ha`, are on the documentation site: see [the ladder of shapes](https://bernard357.github.io/n8n-on-aws/architecture#the-ladder-of-shapes) and [shapes](https://bernard357.github.io/n8n-on-aws/shapes), with the cost and the smoke-test status of each. The samples are in [fixtures/configuration](fixtures/configuration).

## Roadmap

| Area | Status |
|---|---|
| Configuration model, profiles, license and FinOps rules | ✅ [#1](https://github.com/bernard357/n8n-on-aws/issues/1) |
| ECS Fargate: network, data, services, ALB, CloudFront (ALB or task origin), Cognito and OIDC on the ALB, budgets, schedules | ✅ [#2](https://github.com/bernard357/n8n-on-aws/issues/2) |
| Smoke test of `minimal` (CloudFront to task, Aurora Serverless, runners) on a real account | ✅ |
| CloudWatch dashboard and alarms generated from the deployed resources | ✅ [#3](https://github.com/bernard357/n8n-on-aws/issues/3) |
| Smoke test of the ALB and queue shapes (Spot workers, ElastiCache Serverless, NAT) and of both dashboards | ✅ [#3](https://github.com/bernard357/n8n-on-aws/issues/3) |
| Smoke test of the split topology (webhook processors) behind an HTTPS ALB with a Cognito login wall | ✅ |
| Smoke test of multi-main (needs an n8n Enterprise license) | not planned |
| Verify Aurora scale-to-zero, binary-data defaults and public paths (measured on a real account) | ✅ [#4](https://github.com/bernard357/n8n-on-aws/issues/4) |
| Worker scaling on queue depth (0 → 3 → 0 on a real account), n8n Prometheus metrics in CloudWatch | ✅ [#5](https://github.com/bernard357/n8n-on-aws/issues/5) |
| Cognito at the edge (`cloudfront-cognito`, Lambda@Edge): redirect and open paths smoke-tested | ✅ [#6](https://github.com/bernard357/n8n-on-aws/issues/6) |
| WAF and IP allow-list on CloudFront, smoke-tested on a real sub-domain | ✅ [#7](https://github.com/bernard357/n8n-on-aws/issues/7) |
| Cost estimate in `plan`, `max_monthly_usd` guard | ✅ [#8](https://github.com/bernard357/n8n-on-aws/issues/8) |
| `n8n-on-aws init` assistant | ✅ [#9](https://github.com/bernard357/n8n-on-aws/issues/9) |
| ECS on EC2 capacity (Auto Scaling groups, Spot hosts for workers) | ✅ [#10](https://github.com/bernard357/n8n-on-aws/issues/10) |
| EKS with the official Helm chart (Auto Mode or managed nodes, KEDA, External Secrets, Pod Identity, ALB with Cognito or OIDC) | ✅ smoke-tested on a new Auto Mode cluster; CloudFront in front of EKS smoke-tested with the edge wall [#11](https://github.com/bernard357/n8n-on-aws/issues/11) |
| Cross-region backup copies, smoke-tested through the nightly rule and a restore | ✅ [#12](https://github.com/bernard357/n8n-on-aws/issues/12) |
| Overview dashboard across deployments (`overview` verb) | implemented, smoke test pending [#13](https://github.com/bernard357/n8n-on-aws/issues/13) |
| CloudWatch Application Signals (spike): measured, not worth a default, see the [design note](documentation/application-signals-workbook.md) | ✅ [#14](https://github.com/bernard357/n8n-on-aws/issues/14) |
| Workflow role `<name>-workflows` that n8n assumes to reach Bedrock and other AWS services; EKS declared `C1` | implemented, smoke test pending [#20](https://github.com/bernard357/n8n-on-aws/issues/20) |

On EKS the load balancer is created by the AWS Load Balancer Controller after the Helm release; the stack waits for it by name, then points `ingress.domain` at it, or at CloudFront when it is in front.
