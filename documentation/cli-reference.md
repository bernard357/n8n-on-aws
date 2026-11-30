---
title: CLI reference
description: The verbs and flags of n8n-on-aws.
---

# CLI reference

The command line has nine verbs. You write a file with `init`, check it with `validate` and `plan`, create it with `deploy`, and remove it with `destroy` and `cleanup`. This page lists each verb with its flags. For a walk through, see [getting started](/getting-started).

Every verb except `init`, `overview` and `schema` takes `-f FILE`. `--set KEY=VALUE` overrides a value and can be repeated, for example `--set topology.mode=queue`.

| Verb | Purpose | Flags |
| --- | --- | --- |
| `init` | Answer questions, get a commented `n8n.yaml` | `-o`, `--force`, `--offline`, `--plain`, `--from SAMPLE`, `--yes` |
| `validate` | Check the file against the schema and the rules, with no AWS call | `-f`, `--set` |
| `plan` | Show the resolved deployment | `-f`, `--set`, `--show-env`, `--format text\|json`, `--cost` |
| `deploy` | Deploy with the CDK CLI | `-f`, `--set`, `--dry-run`, `--show-env`, `-o`, `--yes` |
| `diff` | Compare with the deployed stacks | `-f`, `--set` |
| `destroy` | Delete the stacks, data is retained; stops with a hint on a protected database outside `dev` | `-f`, `--set`, `--yes` |
| `cleanup` | Delete the log groups, the DNS validation record and the edge function that outlive `destroy`; `--purge` adds the secret and the snapshots. Without a terminal it needs `--yes` | `-f`, `--set`, `--yes`, `--purge` |
| `overview` | One dashboard across the deployments of a region | `--region`, `--deploy`, `--delete`, `--format` |
| `schema` | Print the JSON Schema of the file | `-o` |

Point your editor at [`schema/n8n-on-aws.v1.json`](https://github.com/bernard357/n8n-on-aws/blob/main/schema/n8n-on-aws.v1.json) for completion.

## Finding codes {#finding-codes}

Every finding of `validate`, `plan` and `deploy` has a stable code, and an error stops `deploy`. The codes, their meaning and their fix are in [finding codes](/finding-codes).

The design of the verbs is in [CLI and assistant mode](/cli-design-workbook).
