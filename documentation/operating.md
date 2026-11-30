---
title: Operating
description: The per-deployment dashboard, the alarms, and the overview across deployments.
---

# Operating

Once n8n runs, the question you ask most is "is it healthy, and what does it cost?". Each deployment answers it with a CloudWatch dashboard that the tool generates from the resources it created, so that the dashboard always matches the deployment and never shows a graph of something that does not exist. When you run several deployments, one overview dashboard tells you which one needs you.

This page describes the dashboard, the alarms and the overview. It applies to every deployment, and you do not need to write any configuration to get them. CloudWatch is the AWS service that stores metrics and logs. See [concepts](/concepts) for other terms.

## Dashboard {#dashboard}

Each deployment gets one dashboard, named after the deployment and printed as the `DashboardUrl` output. It follows the configuration:

- a header with the edition, the version and links to n8n, its logs and its ECS cluster
- alarm status, and task counts per role when Container Insights is on
- CloudFront (metrics from us-east-1) or the load balancer
- CPU and memory of each n8n role, and of the runner sidecars with Container Insights
- Logs Insights tables of recent errors per role
- the database, queue, EFS, bucket, NAT and origin-updater Lambda, when they exist
- links to Cost Explorer, the budget and cost anomalies

Resources outside AWS, such as an external database or Redis, or the NAT of an existing VPC, appear as a note and are never silently left out. A test checks that every resource of a monitored type in the templates has a widget.

Turn the dashboard off with `observability.dashboard.enabled: false`, which is the default for `nano`. The first 3 dashboards of an account are free, then each costs $3 a month (finding `F5`).

## Alarms {#alarms}

Alarms are always created, because the dashboard shows their status. They send email only when `observability.alarms.email` is set. A deployment has about 5 to 12 alarms, at $0.10 a month each. One of them watches the queue backlog, and a failed backup or copy job raises another when backups are on.

```yaml
observability:
  alarms:
    email: [oncall@example.com]
```

## Overview across deployments {#overview}

With several deployments in one account and region, one overview dashboard answers "which one needs me?".

```bash
n8n-on-aws overview --region eu-west-3            # list what it finds, write nothing
n8n-on-aws overview --region eu-west-3 --deploy   # write the dashboard n8n-on-aws-overview
n8n-on-aws overview --region eu-west-3 --delete   # remove it
```

It has one row per deployment: alarm status, service CPU and running tasks, CloudFront or load balancer requests and 5xx, database capacity, and links to the editor, the deployment's own dashboard and Cost Explorer filtered on its tag.

The deployments are found by the `n8n-on-aws:deployment` tag of their stacks, not by name. The dashboard is written with `put-dashboard` and belongs to no stack, so `destroy` leaves it alone. Run `--deploy` again after you add or remove a deployment. It is one more dashboard: $3 a month beyond the first 3 in the account (finding `F10`). The reasons for this design are in the [CLI design note](/cli-design-workbook#overview-dashboard).
