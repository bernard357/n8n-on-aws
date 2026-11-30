---
title: Why n8n on your own AWS account
description: Why run n8n in your own AWS account, what n8n-on-aws does and does not do, and who it is for.
---

# Why n8n on your own AWS account

[n8n](/n8n-workbook) is a workflow automation tool. You can use it as a hosted service from n8n, or run it yourself. This page explains why you might run it in your own AWS account, and what `n8n-on-aws` adds. Read it before you install anything.

## Three reasons to run it yourself {#reasons}

**Your data stays where you put it.** The workflows, the credentials they use and the history of their executions sit in a database in your account and your region. You choose the region, the encryption key and the backups, which matters when a contract or a regulation names a place for the data.

**Workflows can use AWS identity.** When n8n runs inside your account, a workflow can call Amazon Bedrock, S3, SQS or SNS with an IAM role instead of a stored access key. A security review usually rejects long-lived keys pasted in an editor first. The tool creates one role per deployment, `<name>-workflows`, that n8n assumes and that grants nothing until you attach policies to it. The [guide](/guides/aws-services-from-workflows) shows the steps, and the [n8n workbook](/n8n-workbook#aws-services) says what n8n supports.

**Cost follows your load.** A hosted plan is billed by the executions it runs. On your account you pay for the infrastructure instead: about $4 a month for a personal `nano` deployment, about $72 for a small team, and about $993 for a split topology that absorbs bursts of webhooks (see [shapes](/shapes)). A paid n8n edition adds its own license fee. Compare both with n8n's [pricing page](https://n8n.io/pricing/) for your volume.

## What n8n-on-aws does {#does}

You describe the deployment in one YAML file. The tool validates it, shows the monthly cost, and generates the AWS CDK stacks that create it, from one Fargate task to multi-main high availability on ECS or EKS. For each resource, you either let the tool create it or point it to one you already have.

- It rejects combinations that n8n or its license do not allow, before anything is created. See [finding codes](/finding-codes).
- It prints a monthly estimate before you deploy. See [getting started](/getting-started#cost).
- It gives each deployment a dashboard and alarms. See [operating](/operating).

## What it does not do {#does-not}

- It does not run n8n for you. You own the account, the bill and the upgrades.
- It does not manage your workflows. It deploys n8n, not what you build in it.
- It does not give legal advice on n8n's license. It encodes n8n's published terms as rules, and the terms stay between you and n8n.
- It does not write IAM policies for your workflows. It creates the role, and you attach the permissions with your own IAM process.

## Who it is for {#who}

- A person or a small team that wants n8n on AWS for the price of a few coffees. Start with `nano` or `minimal`.
- A platform team that wants repeatable deployments, a cost ceiling and a login wall in front of the editor.
- A team that already runs Kubernetes and wants the official Helm chart on EKS.

If you have never used n8n, read the [n8n workbook](/n8n-workbook) next. If you know it, go to [getting started](/getting-started).
