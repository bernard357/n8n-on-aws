---
title: Concepts
description: The words used on this site, in two or three sentences each, with a link to the page that goes deeper.
---

# Concepts

This page is the glossary of the site. Every other page links here the first time it uses a word that a newcomer may not know. Each entry has two or three sentences and a link to the detailed page.

## n8n roles {#roles}

n8n runs as up to four kinds of process. The **main** process serves the editor and the API, and runs triggers and schedules. A **webhook** processor only receives webhook calls, so that bursts do not slow the editor. A **worker** runs the executions that main hands over through a queue. A **runner** is a small sidecar container next to main or a worker that runs the code of Code nodes.

More in [n8n deployment options](/deployment-options-workbook#n8n-process-roles).

## Topologies {#topologies}

The topology says which roles run. `single` is one main process that does everything. `queue` adds workers, which needs PostgreSQL and a Redis-compatible queue. `split` also adds webhook processors. `multi-main` runs several main processes for high availability and needs the Enterprise edition.

More in [n8n deployment options](/deployment-options-workbook#topology-ladder-folding-vs-splitting) and in the [guide to scale workers](/guides/scale-workers).

## Editions and the Sustainable Use License {#editions}

n8n has four self-hosted editions: `community`, `registered-community` (free, with a key you get by registering an email address), `business` and `enterprise` (paid). The community editions come under the Sustainable Use License, which allows internal business, personal and non-commercial use, and not a service for third parties. The file records the edition and your intended use, and the rules check both.

More in [licensing](/licensing-workbook).

## Profiles {#profiles}

A profile is a t-shirt size, from `nano` to `xlarge`. It sets defaults for the topology, the sizes, the database and the ingress, and any key you write in the file wins over it. `small` is the default.

More in the [configuration reference](/configuration-reference#profiles).

## Kinds: create, existing and external {#kinds}

Each resource that the tool might own has a `kind`. With `create`, the tool builds it. With `existing`, you give the identifiers of one that is already in your account. With `external`, the resource lives outside the control of the tool, such as a database in another network.

More in the [guide to existing resources](/guides/existing-resources).

## Stacks, the CDK and CloudFormation {#stacks}

The AWS CDK is a toolkit that turns code into CloudFormation templates. CloudFormation is the AWS service that creates the resources of a template, as a group called a stack. One file gives one CDK app and a few stacks named after the deployment: `network`, `data`, `n8n`, and sometimes `edge` and `backup-copy`. `cdk bootstrap` prepares an account and a region once, so that the CDK can upload its files there.

More in [architecture](/architecture#the-stacks) and [getting started](/getting-started#bootstrap).

## Fargate, ECS and EKS {#runtimes}

Amazon ECS runs containers on AWS. With Fargate, AWS runs the servers; with EC2 capacity, you run a group of hosts. Amazon EKS is managed Kubernetes. The `runtime` section picks one of them, and the n8n roles are the same everywhere.

More in the [ladder of shapes](/architecture#the-ladder-of-shapes) and the [EKS guide](/guides/eks).

## Spot {#spot}

Spot capacity is spare AWS capacity sold at a lower price, which AWS can take back with short notice. It suits workers, because a job that was interrupted goes back to the queue. It does not suit main, which would lose its triggers while it restarts (finding `T15`).

More in [FinOps](/finops-workbook#principles).

## CloudFront and VPC origins {#cloudfront}

Amazon CloudFront is a content delivery network that answers users from a location near them and ends HTTPS there. The origin is the server behind it. With `origin: task`, CloudFront reaches the Fargate task directly, which needs no load balancer and no NAT gateway. With `origin: alb`, it reaches an internal load balancer through a VPC origin, a private path inside your network.

More in [FinOps](/finops-workbook#two-ingress-paths-two-audiences).

## Login walls {#login-walls}

A login wall asks users to sign in before they can reach the n8n editor, on top of n8n's own accounts. Webhook paths bypass it, so that outside services can still call n8n. The modes are `ip-allowlist`, `alb-cognito`, `alb-oidc` and `cloudfront-cognito`.

More in the [login wall guide](/guides/login-wall).

## Findings and codes {#findings}

`validate`, `plan` and `deploy` report findings, each with a stable code such as `T14` or `L2`. An error stops `deploy`; a warning and an info do not. The letter says what kind of check it is.

More in [finding codes](/finding-codes).
