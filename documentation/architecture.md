---
title: Architecture
description: The ladder of shapes from nano to enterprise-ha, and the stacks a deployment is split into.
---

# Architecture

A deployment is a set of AWS resources that run the n8n roles, and a few stacks that group them. This page shows the shapes you can pick, from one container to Kubernetes, and the stacks that a file creates, so that you know what to expect in your account. The words are explained in [concepts](/concepts).

## The ladder of shapes

Each rung adds capacity and cost. The same file grammar covers all of them. The costs in the diagram are monthly, in USD, from `plan --cost` in us-east-1 with the prices of 2026-11-19.

```mermaid
flowchart TD
    nano["nano: one Fargate Spot task, SQLite on EFS (about $4)"]
    minimal["minimal and small-team: one task, Aurora Serverless (about $72 to $84)"]
    queue["queue-workers: main plus Spot workers, ElastiCache (about $187)"]
    split["split-webhooks: webhook processors, WAF, Cognito at the edge"]
    ha["enterprise-ha: multi-main, provisioned Aurora Multi-AZ, KMS"]
    k8s["eks-new-cluster and eks-existing-cluster: official Helm chart"]
    lz["existing-landing-zone: reuse VPC, database, bucket, Cognito"]
    nano --> minimal --> queue --> split --> ha
    queue --> k8s
    minimal --> lz
```

See [Shapes](/shapes) for the cost and status of each sample.

## The stacks

One file maps to one CDK app and to a set of CloudFormation stacks named after the deployment.

```mermaid
flowchart LR
    network["name-network: subnets, firewalls"]
    data["name-data: database, EFS, bucket, secrets, backups"]
    n8n["name-n8n: ECS services or EKS Helm release, ingress, dashboard"]
    edge["name-edge: us-east-1 resources for CloudFront, Lambda@Edge login wall"]
    copy["name-backup-copy: vault and key in the copy region"]
    network --> data --> n8n
    edge -.-> n8n
    data -.-> copy
```

| Stack | Holds | Created when |
| --- | --- | --- |
| `network` | Subnets for ingress, tasks and data, and their firewalls | Always, unless you reuse a VPC |
| `data` | State that outlives n8n tasks, most of it retained on deletion | Always |
| `n8n` | One ECS service per role (or one Helm release on EKS) and the way users reach it | Always |
| `edge` | Global resources that AWS only accepts in `us-east-1` | CloudFront with a certificate, WAF or the edge login wall |
| `backup-copy` | A vault and its key in the copy region, retained on deletion | Cross-region backup is configured |

The design choices behind these shapes are in [Deployment options](/deployment-options-workbook) and the [configuration reference](/configuration-reference).
