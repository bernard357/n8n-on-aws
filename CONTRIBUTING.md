# Contributing

Thank you for looking at n8n-on-aws. Read [AGENTS.md](AGENTS.md) for the conventions in full. This page is the short version.

## Set up

```shell
$ make setup
```

This needs Python 3.12 or later, [`uv`](https://docs.astral.sh/uv/) and Node.js. Invoke the tools of the virtual environment directly (`.venv/bin/pytest`), and do not activate it.

## The gate

```shell
$ make lint
$ make validate
$ make test
```

`make lint` is the single gate: Ruff, mypy in strict mode and markdownlint. There is no pre-commit hook. Run a single test file while you work with `.venv/bin/pytest tests/test_rules.py`.

## Changing the grammar

A change to the configuration grammar touches four places together:

1. the models, in `src/n8n_on_aws/config/models.py`
2. the rules, in `src/n8n_on_aws/config/rules.py`
3. the JSON Schema, regenerated with `make schema`
4. the [configuration reference](documentation/configuration-reference.md)

The samples in `fixtures/configuration/` must keep validating (`make validate`). Every rule has a stable code and a failing-input test in `tests/test_rules.py`.

## Smoke tests and cleanup

Tests never deploy. A real deployment needs a real AWS account, costs money and must be agreed with the maintainer first. If you run one:

- use a throwaway account or region, and `environment: dev`
- run `destroy` and then `cleanup` when you are done, and check in the console that nothing remains
- never put a secret value in a configuration file: secrets are `{secret, key}` references to Secrets Manager

## Pull requests

Open an issue first for anything larger than a fix. Keep a change focused, add a line under `## Unreleased` in [CHANGES.md](CHANGES.md), and explain in the pull request what you ran to check it.
