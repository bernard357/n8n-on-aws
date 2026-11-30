---
title: Shapes
description: The nine sample configurations, from smallest to largest, with their monthly cost and smoke-test status.
---

# Shapes

Each sample in [`fixtures/configuration/`](https://github.com/bernard357/n8n-on-aws/tree/main/fixtures/configuration) is one shade of n8n on AWS. Costs come from `plan --cost` (USD a month, region `us-east-1` prices, see [FinOps](/finops-workbook)). Every shape is synthesized and asserted in the test suite. The status column only says more when a real-account smoke test is recorded in the [roadmap](https://github.com/bernard357/n8n-on-aws#roadmap).

| Sample | Monthly cost | Smoke-test status |
| --- | --- | --- |
| [`nano`](#nano) | $4 | Cognito login wall at the edge smoke-tested |
| [`minimal`](#minimal) | $72 | Deployed to a real account |
| [`small-team`](#small-team) | $91 | Synthesized only |
| [`backup-cross-region`](#backup-cross-region) | $79 | Smoke-tested through the nightly rule and a restore |
| [`ec2-capacity`](#ec2-capacity) | $191 | Synthesized only |
| [`queue-workers`](#queue-workers) | $187 | ALB and queue shapes smoke-tested |
| [`split-webhooks`](#split-webhooks) | $993 | Split topology smoke-tested |
| [`existing-landing-zone`](#existing-landing-zone) | $95 | Synthesized only |
| [`eks-new-cluster`](#eks-new-cluster) | $186 | Smoke-tested on a new Auto Mode cluster |
| [`eks-existing-cluster`](#eks-existing-cluster) | $146 | Synthesized only |
| [`enterprise-ha`](#enterprise-ha) | $2,056 | Not planned: multi-main needs an n8n Enterprise licence |

## nano

Fargate Spot and SQLite on EFS behind CloudFront (no ALB, no NAT), HTTPS on your domain, Cognito at the edge, a budget and office hours. No paid n8n licence.

## minimal

A name and a community usage declaration. The `small` profile gives one Fargate task behind CloudFront, Aurora Serverless v2 and a new VPC.

## small-team

Registered community edition, Aurora Serverless, CloudFront with Cognito and MFA, backups, alarms and a budget.

## backup-cross-region

Daily AWS Backup of the database and files, copied to a vault in another region, with the encryption key secret replicated there.

## ec2-capacity

Queue mode on ECS with EC2 hosts: a Graviton on-demand group for main, and a Spot group from zero for workers.

## queue-workers

Business edition, queue mode, Spot workers scaled on queue depth, ElastiCache Serverless, S3 binary data and Entra ID through ALB OIDC.

## split-webhooks

Main, webhook processors and workers, with CloudFront and WAF in front of the ALB and Cognito at the edge.

## existing-landing-zone

Brownfield ECS: an existing VPC, cluster, Aurora, bucket, Cognito pool and certificate. Only the n8n services and the cache are created.

## eks-new-cluster

A new EKS Auto Mode cluster with the official n8n Helm chart, KEDA, Aurora Serverless and ElastiCache Serverless.

## eks-existing-cluster

An existing EKS cluster with KEDA and the AWS Load Balancer Controller already installed, and an external PostgreSQL and Redis.

## enterprise-ha

Multi-main Enterprise edition, provisioned Aurora Multi-AZ, a customer-managed KMS key, S3 execution data, n8n OIDC single sign-on and cross-region backups.

The n8n version `2.37.1` in the samples stands for "a pinned release". Pin your own.
