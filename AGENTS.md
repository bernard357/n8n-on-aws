# AGENTS.md — developing n8n-on-aws

`n8n-on-aws` turns one YAML file into an n8n deployment on AWS (CDK in Python, then
CloudFormation). This file is for an agent or agentic IDE **working in this
repository**. What the tool does and how to use it is in [README.md](README.md). The
design rationale is in [documentation](documentation). Link to those rather than
restating them.

## The Makefile is the toolbox

- `make setup`: create `.venv` with uv and install the package with dev tools
- `make lint` / `make format`: ruff, ruff format, mypy (strict), markdownlint
- `make test`: run the pytest suite
- `make validate`: validate every file in `fixtures/configuration/`
- `make schema`: regenerate `schema/n8n-on-aws.v1.json` after changing the models
- `make build`: build the wheel and sdist (version from the git tag via hatch-vcs)
- `make rebase`: rebase local commits onto `main` on the git remote
- `make push`: rebase, then push

## How to implement changes

Edit directly, run `make lint` and `make test`, and commit. The gate is
non-negotiable. A change to the grammar touches four places together: the models
(`config/models.py`), the rules (`config/rules.py`), the JSON Schema (`make schema`),
and the key-by-key reference (`documentation/configuration-reference.md`); the reasoning
behind the grammar is in `documentation/configuration-design-workbook.md`. The samples must
keep validating, and `tests/test_docs.py` fails when a key of the schema is missing from the
reference or a finding code is missing from `documentation/finding-codes.md`.

## Git workflow

- Never auto-commit or auto-stage — stage specific files only.
- Always load the `write-git-commit` skill before committing — it drafts the message, shows it, and waits for approval.

## House conventions

- **src layout.** The package lives in `src/n8n_on_aws/`.
- **Invoke venv binaries directly**: `.venv/bin/pytest`, never `source .venv/bin/activate`.
- **pydantic v2 `BaseModel`, never `@dataclass`.** Models are strict (`extra="forbid"`).
  Resources that may be created or reused are unions discriminated by `kind`.
- **`X | None`, never `Optional[X]`.** 88-character lines, ruff and mypy strict clean.
- **No secret values in configuration.** Secrets are `{secret, key}` references to
  Secrets Manager.
- **Rules have stable codes**: `S` schema, `T` topology and AWS, `L` license, `F`
  FinOps, `C` synthesis, `P` plan (`P1`, an override of a generated variable). Every rule has a
  failing-input test in `tests/test_rules.py`, and every code is listed in
  `documentation/finding-codes.md`.
- **n8n license terms live in one file**, `config/licensing.py`. Correct them there.
- **CDK code lives in `src/n8n_on_aws/cdk/`.** Tests synthesize in-process and assert
  on templates (`tests/test_synth.py`). A test must never run the real `npx cdk deploy`:
  patch `subprocess.call`. A real deployment needs the maintainer's explicit go-ahead.
- **Not-yet-synthesized features** are declared in `cdk/support.py` as `C1` findings,
  never as silent omissions.
- **`plan.py` is pure**: no AWS calls, no CDK imports. Values known only at deploy time
  are `${placeholders}`.
- **Inject an optional boto3 `session`** in any future AWS-calling function.
- **Prefer stdlib and existing dependencies.** A new runtime dependency is a deliberate
  choice, recorded in `pyproject.toml`.
- **Tag-driven releases.** Use `vYYMMDD` tags. Record changes in `CHANGES.md` under
  `## Unreleased`.
