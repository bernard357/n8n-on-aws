---
title: Shapes
description: The eleven sample configurations, from the cheapest to the most expensive, with when to choose each, its monthly cost and its smoke-test status.
---

# Shapes

A shape is a complete `n8n.yaml` that fits one need. The eleven samples below are in [`fixtures/configuration/`](https://github.com/bernard357/n8n-on-aws/tree/main/fixtures/configuration). Start from the one nearest to your need, with `init --from <sample>`, and change what differs. Every sample is validated and synthesized in the test suite, and the status column says whether a real-account smoke test was recorded in the [roadmap](https://github.com/bernard357/n8n-on-aws#roadmap).

The samples are ordered from the cheapest to the most expensive. Costs come from `plan --cost`. The vocabulary is in [concepts](/concepts).

| Sample | Monthly cost | Smoke-test status |
| --- | ---: | --- |
| [`nano`](#nano) | $4 | Cognito login wall at the edge smoke-tested |
| [`minimal`](#minimal) | $72 | Deployed to a real account |
| [`backup-cross-region`](#backup-cross-region) | $72 | Smoke-tested through the nightly rule and a restore |
| [`small-team`](#small-team) | $84 | Synthesized only |
| [`existing-landing-zone`](#existing-landing-zone) | $92 | Synthesized only |
| [`eks-existing-cluster`](#eks-existing-cluster) | $146 | Synthesized only |
| [`eks-new-cluster`](#eks-new-cluster) | $186 | Smoke-tested on a new Auto Mode cluster |
| [`queue-workers`](#queue-workers) | $187 | ALB and queue shapes smoke-tested |
| [`ec2-capacity`](#ec2-capacity) | $191 | Smoke-tested behind an ALB with a custom domain |
| [`split-webhooks`](#split-webhooks) | $993 | Split topology smoke-tested |
| [`enterprise-ha`](#enterprise-ha) | $1,758 | Not planned: multi-main needs an n8n Enterprise license |

Table: monthly cost in USD from `plan --cost` with `aws.region` set to us-east-1, prices of 2026-11-19, default assumptions of each profile. Other regions cost more or less; run `plan --cost` on your own file.

## nano {#nano}

Fargate Spot and SQLite on EFS behind CloudFront (no ALB, no NAT), HTTPS on your domain, Cognito at the edge, a budget and office hours. No paid n8n license.

Choose it when you want the cheapest useful n8n for yourself, and you accept a short stop when the task is replaced.

<<< @/../fixtures/configuration/nano.yaml{yaml}

## minimal {#minimal}

A name and a community usage declaration. The `small` profile gives one Fargate task behind CloudFront, Aurora Serverless v2 and a new VPC.

Choose it when you want a first real deployment from a file of five lines.

<<< @/../fixtures/configuration/minimal.yaml{yaml}

## backup-cross-region {#backup-cross-region}

Daily AWS Backup of the database and files, copied to a vault in another region, with the encryption key secret replicated there.

Choose it when you must survive the loss of a region. The estimate leaves out the transfer and the second vault (`F11`).

<<< @/../fixtures/configuration/backup-cross-region.yaml{yaml}

## small-team {#small-team}

Registered community edition, Aurora Serverless, CloudFront with Cognito and MFA, backups, alarms and a budget.

Choose it when a small team shares the editor and wants a login wall, backups and alarms.

<<< @/../fixtures/configuration/small-team.yaml{yaml}

## existing-landing-zone {#existing-landing-zone}

Brownfield ECS: an existing VPC, cluster, Aurora, bucket, Cognito pool and certificate. Only the n8n services and the cache are created.

Choose it when your account already has a VPC, a database, a bucket, a Cognito pool and a certificate to reuse.

<<< @/../fixtures/configuration/existing-landing-zone.yaml{yaml}

## eks-existing-cluster {#eks-existing-cluster}

An existing EKS cluster with KEDA and the AWS Load Balancer Controller already installed, and an external PostgreSQL and Redis.

Choose it when your team runs a Kubernetes cluster that already has KEDA and the load balancer controller.

<<< @/../fixtures/configuration/eks-existing-cluster.yaml{yaml}

## eks-new-cluster {#eks-new-cluster}

A new EKS Auto Mode cluster with the official n8n Helm chart, KEDA, Aurora Serverless and ElastiCache Serverless.

Choose it when you want Kubernetes and the official Helm chart, with the cluster created for you.

<<< @/../fixtures/configuration/eks-new-cluster.yaml{yaml}

## queue-workers {#queue-workers}

Business edition, queue mode, Spot workers scaled on queue depth, ElastiCache Serverless, S3 binary data and Entra ID through ALB OIDC.

Choose it when executions are long or frequent, and you want workers that scale on the queue and sign in with your identity provider.

<<< @/../fixtures/configuration/queue-workers.yaml{yaml}

## ec2-capacity {#ec2-capacity}

Queue mode on ECS with EC2 hosts: a Graviton on-demand group for main, and a Spot group from zero for workers.

Choose it when you hold Savings Plans or Reserved Instances, or need more memory per vCPU than Fargate offers.

<<< @/../fixtures/configuration/ec2-capacity.yaml{yaml}

## split-webhooks {#split-webhooks}

Main, webhook processors and workers, with CloudFront and WAF in front of the ALB and Cognito at the edge.

Choose it when bursts of webhook calls must not slow the editor, and you want a firewall in front.

<<< @/../fixtures/configuration/split-webhooks.yaml{yaml}

## enterprise-ha {#enterprise-ha}

Multi-main Enterprise edition, provisioned Aurora Multi-AZ, a customer-managed KMS key, S3 execution data, n8n OIDC single sign-on and cross-region backups.

Choose it when the editor and the triggers must survive the loss of a process or a zone. It needs an Enterprise license.

<<< @/../fixtures/configuration/enterprise-ha.yaml{yaml}

## Why `split-webhooks` costs $993 {#why-split-webhooks-costs-993}

Most of the cost is fixed, whatever the traffic: $910 of the $993 in the estimate. The total comes from these components:

| Component | Monthly cost | What it is |
| --- | ---: | --- |
| Database | $380 | Aurora Serverless v2 with two instances at a floor of 2 capacity units, because the sample sets `min_acu: 2` and one reader, plus $30 of storage and I/O |
| Queue | $256 | Two `cache.r7g.large` nodes of ElastiCache |
| Network | $177 | Three NAT gateways (one per availability zone), and three interface endpoints in each of three zones |
| Compute | $95 | Fargate tasks for main, two or more webhook processors and two or more workers |
| Ingress and firewall | $57 | The load balancer, CloudFront, the login wall and a web ACL with four rules |
| Observability and secrets | $28 | The dashboard, about 15 alarms, 9 n8n metrics, logs and 3 secrets |

Table: monthly cost in USD of `split-webhooks`, from `plan --cost` in us-east-1 with the prices of 2026-11-19.

The three NAT gateways come from `nat: per-az`, and the two cache nodes from the provisioned `elasticache` kind. Choosing `nat: single`, `elasticache-serverless` and a lower `min_acu` lowers the floor. Check each change with `plan --cost`.

The n8n version `2.37.1` in the samples stands for "a pinned release". Pin your own.
