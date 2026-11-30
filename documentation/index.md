---
layout: home
title: n8n-on-aws
hero:
  name: n8n-on-aws
  text: One YAML file, every shade of n8n on AWS
  tagline: A configuration-driven CLI that turns a typed, validated YAML file into AWS CDK stacks, from one Fargate task to multi-main HA.
  image:
    src: /hero.png
    alt: A house painted in shades of blue, next to a fan of color swatches labeled nano, small and queue
  actions:
    - theme: brand
      text: Getting started
      link: /getting-started
    - theme: alt
      text: Why
      link: /why
    - theme: alt
      text: What is n8n?
      link: /n8n-workbook
    - theme: alt
      text: Concepts
      link: /concepts
features:
  - title: Validated before it deploys
    details: A rule engine checks topology, n8n license terms and FinOps choices. Every finding has a stable code.
  - title: The cost is in the plan
    details: "plan --cost prints a monthly estimate per component from the AWS Price List API, before anything is created."
  - title: Creates or reuses
    details: Each resource is created, or points to one that already exists in your landing zone.
---

n8n is a workflow automation tool that you can run in your own AWS account. Running it well takes many choices: where the database lives, how workers scale, who may sign in, what it costs. n8n-on-aws turns one validated YAML file into the AWS stacks that make those choices, and prints the monthly cost before it creates anything.

New here? Read [why](/why) to see whether it fits you, [n8n](/n8n-workbook) if you have never used it, and [concepts](/concepts) for the vocabulary. Then follow [getting started](/getting-started).

## Quick start {#quick-start}

```bash
uvx n8n-on-aws init                       # questions, then a commented n8n.yaml
uvx n8n-on-aws plan -f n8n.yaml --cost    # resolved plan and monthly cost
uvx n8n-on-aws deploy -f n8n.yaml --dry-run
```

`init` writes the file, `plan` shows what it resolves to, and `deploy --dry-run` synthesizes the stacks locally without any AWS call. The [getting started](/getting-started) page goes through a real deployment and its teardown.

## Four runtimes {#runtimes}

The n8n roles (main, webhook processors, workers) are the same everywhere. `runtime` only picks the AWS building blocks that run them.

| You are... | Use |
| --- | --- |
| New to n8n on AWS, small or medium workload, cost-sensitive | `runtime.platform: ecs` on Fargate, `ingress.kind: cloudfront` |
| Handling many webhooks or a steady execution load | ECS on Fargate, `topology.mode: queue` or `split`, workers on Spot |
| Holding Savings Plans or Reserved Instances, or needing more memory per vCPU | ECS on EC2 hosts (`runtime.ecs.capacity: ec2`), Graviton by default, workers on Spot hosts |
| Already running Kubernetes | `runtime.platform: eks`, the official n8n Helm chart on a new or an existing cluster |

See the [ladder of shapes](/architecture#the-ladder-of-shapes) and the [sample configurations](/shapes).

::: warning Always destroy what you test
A deployment costs money while it exists. `nano` is about $4 a month and `minimal` about $72, from `plan --cost` in us-east-1 with the prices of 2026-11-19. Run `destroy` and `cleanup` when you are done.
:::
