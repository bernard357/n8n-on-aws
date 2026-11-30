# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through [GitHub private vulnerability reporting](https://github.com/bernard357/n8n-on-aws/security/advisories/new). Do not open a public issue.

Include the version or commit, the configuration file (with secrets removed) and the steps to reproduce. You get a first answer within a week.

## Scope

n8n-on-aws generates AWS CDK stacks. In scope: generated templates that open access they should not, secrets that end up in configuration or logs, and unsafe defaults. Out of scope: vulnerabilities in n8n itself (report them to n8n) and in AWS services.

The project is pre-alpha, and only the latest release is supported.
