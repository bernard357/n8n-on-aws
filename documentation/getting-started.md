---
title: Getting started
description: Build the nano deployment from an empty directory to a running n8n, then remove it. Prerequisites, CDK bootstrap, init, plan, deploy, destroy and cleanup.
---

# Getting started

This page takes one deployment from an empty directory to a running n8n, then removes it. You will write a small file, read what it would cost, deploy it, open n8n in your browser and tear it down. If you do not know what n8n is, read [why](/why) and the [n8n workbook](/n8n-workbook) first. Words such as "stack" and "profile" are explained in [concepts](/concepts).

## What you will build {#build}

The `nano` shape is the cheapest useful n8n. One small container runs the editor and the workflows. A file system keeps the data, and CloudFront puts HTTPS and a login in front.

```mermaid
flowchart LR
    user["You, in a browser"]
    dns["Your domain in Route 53"]
    cf["CloudFront with a Cognito login wall"]
    task["One Fargate Spot task: n8n and its runner"]
    efs["EFS: SQLite database and files"]
    user --> dns --> cf --> task --> efs
```

It costs about $4 a month while it exists, because it stops outside office hours. See the [other shapes](/shapes) when you need more. Plan on about 15 minutes to deploy and about 15 more to destroy. A deployment on ECS took 12 to 17 minutes on a real account, and `destroy` about 14.

## Prerequisites {#prerequisites}

- Python 3.12 or later and [`uv`](https://docs.astral.sh/uv/), which runs the tool.
- Node.js, which runs the AWS CDK command line (`npx aws-cdk@2`).
- AWS credentials for the target account.
- A domain in a Route 53 hosted zone, if you want the full `nano` sample. Without one, start from `minimal`, which uses the default CloudFront address.

## Bootstrap the account {#bootstrap}

`cdk bootstrap` prepares an account and a region once. It creates a bucket and a few roles that the CDK uses to upload the files of your deployment and to deploy them. Without it, `deploy` has nowhere to put the files and stops.

```bash
npx aws-cdk@2 bootstrap aws://ACCOUNT/REGION
```

CloudFront needs a certificate in `us-east-1`, so bootstrap that region too when you use CloudFront with a domain. The bootstrap stack is named `CDKToolkit`, and `destroy` does not remove it.

## Write the file {#write}

```bash
uvx n8n-on-aws init
```

The assistant asks a few questions and writes a commented `n8n.yaml`. It only writes the choices that differ from the profile you pick. Use `--offline` when you have no AWS credentials yet, and `--from nano` to start from a sample.

## Check the plan and its cost {#cost}

```bash
uvx n8n-on-aws validate -f n8n.yaml
uvx n8n-on-aws plan -f n8n.yaml --cost
```

`plan --cost` prints the monthly estimate in USD, from the prices of the AWS Price List API, cached in the tool. This is the end of the output for the `nano` sample:

```text
Monthly cost estimate (USD, us-east-1, prices of 2026-11-19)
  component          fixed     usage
  compute             1.41      0.00
  network             1.19      0.00
  ingress             0.00      0.00
  edge                0.00      0.06
  storage             0.00      0.30
  security            0.80      0.00
  observability       0.30      0.25
  total               3.70      0.61   = 4.31 a month
```

The fixed column is what the deployment costs at its minimum size with no traffic, and the usage column follows the traffic assumptions of the file. Three reference points, from the samples:

| Sample | What it builds | Monthly cost |
| --- | --- | ---: |
| `nano` | One Fargate Spot task, SQLite on EFS, behind CloudFront | $4 |
| `minimal` | One Fargate task, Aurora Serverless v2, behind CloudFront | $72 |
| `queue-workers` | Queue mode, Spot workers, ElastiCache Serverless, S3 binary data | $187 |

Table: monthly cost in USD from `plan --cost` in us-east-1, with the prices of 2026-11-19.

Add `finops.max_monthly_usd` to stop a deployment whose estimate is above your limit.

## Deploy {#deploy}

```bash
uvx n8n-on-aws deploy -f n8n.yaml --dry-run   # synthesize locally, no AWS call
uvx n8n-on-aws diff -f n8n.yaml
uvx n8n-on-aws deploy -f n8n.yaml
```

After the first deployment, open the URL printed as the `Url` output and create the n8n owner account.

### When `deploy` fails {#deploy-fails}

1. Read the last error of the CDK output. A finding with an error level stops the run before AWS is called, and names the key to change.
2. A message such as `Has the environment been bootstrapped?` means the account or the region is not bootstrapped. See [bootstrap](#bootstrap).
3. A failed first deployment leaves its stack in `ROLLBACK_COMPLETE`. Delete the stack in the CloudFormation console or with `aws cloudformation delete-stack`, then deploy again.
4. A new task that never becomes healthy and gives a 504 is most often an out-of-memory kill. See [troubleshooting](/troubleshooting#out-of-memory).
5. After you fix the cause, run `deploy` again. It continues from the state in AWS.

## Destroy and clean up {#destroy}

```bash
uvx n8n-on-aws destroy -f n8n.yaml
uvx n8n-on-aws cleanup -f n8n.yaml            # hours later, with cloudfront-cognito
uvx n8n-on-aws cleanup -f n8n.yaml --purge    # also the retained secret and snapshots
```

`destroy` deletes the stacks. The encryption key secret, the database snapshots, the bucket and EFS are retained, except with `environment: dev`. When the managed database has deletion protection and the environment is not `dev`, `destroy` stops with a hint: set `environment: dev` or `database.deletion_protection: false`, deploy again, then destroy.

`cleanup` deletes what outlives `destroy`: the log groups of the stacks and of the CDK helper functions (in the deployment region, in us-east-1 and in the backup copy region, plus `/aws/containerinsights/<name>/` on EKS), the DNS validation record of a certificate the tool created, and the Lambda@Edge function. It asks first, and without a terminal it needs `--yes`. `--purge` also deletes the encryption key secret and the database snapshots. It makes backups unreadable, so it lists what it deletes and asks first.

CDK assets live in the bootstrap stack `CDKToolkit`, which `destroy` does not remove. For what to do when something is left, see [troubleshooting](/troubleshooting#leftovers).

## Where to go next {#next}

- Pick a [shape](/shapes) that fits your need.
- Add a [domain](/guides/custom-domain) and a [login wall](/guides/login-wall).
- Look at [operating](/operating) to see your dashboard.
