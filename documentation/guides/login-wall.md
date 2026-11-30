---
title: Choose a login wall
description: Pick between ip-allowlist, alb-cognito, alb-oidc and cloudfront-cognito to protect the n8n editor.
---

# Choose a login wall

n8n has its own accounts, but its login page is on the internet like the rest of the editor. A login wall is a second door in front of the editor: before a visitor can even load the page, the network layer asks them to sign in, or checks where they come from. Webhook paths bypass the wall, because outside services call them without a person to sign in.

This guide helps you choose among four modes of `auth.mode`. You need to know whether your ingress is CloudFront or a load balancer (an ALB), which the [concepts](/concepts#cloudfront) page explains.

## The short answer {#short}

```mermaid
flowchart TD
    start["Who must reach the editor?"]
    start -->|"A fixed set of addresses"| ip["ip-allowlist"]
    start -->|"People who sign in"| kind{"ingress.kind"}
    kind -->|"alb"| idp{"Do you have an identity provider?"}
    kind -->|"cloudfront"| cf["cloudfront-cognito"]
    idp -->|"No, use a user pool"| alb1["alb-cognito"]
    idp -->|"Yes: Entra ID, Okta, Google"| alb2["alb-oidc"]
```

## The four modes {#modes}

| Mode | Works with | How it works | Cost |
| --- | --- | --- | --- |
| `ip-allowlist` | ALB or CloudFront | On an ALB, a security group admits only `ingress.allowed_cidrs`. On CloudFront, a web ACL blocks other addresses except on the public paths | The ALB path is free. A web ACL costs $5 a month plus rules |
| `alb-cognito` | ALB | The load balancer sends visitors to Amazon Cognito and forwards only signed-in requests. No Lambda function | Cognito is free up to 10,000 monthly active users |
| `alb-oidc` | ALB | The same, with any OpenID Connect provider | The ALB only |
| `cloudfront-cognito` | CloudFront | A Lambda@Edge function checks the sign-in on editor requests only. It needs a domain of yours | About $0.60 per million editor requests, plus duration (`F7`) |

With `none`, only n8n's own login protects the editor. n8n's single sign-on (`auth.n8n_sso`) is a different feature: it replaces n8n's login page for a paid edition, and it can run on top of a wall.

## Examples {#examples}

A user pool that the tool creates, for a deployment behind CloudFront:

```yaml
auth:
  mode: cloudfront-cognito
  cognito:
    kind: create
    mfa: optional
    invite: [me@example.com]
```

`invite` creates the users when you deploy, and Cognito emails each one a temporary password. The [`nano`](/shapes#nano) and [`small-team`](/shapes#small-team) samples use this.

An identity provider that you already run, behind an ALB:

```yaml
auth:
  mode: alb-oidc
  oidc:
    issuer: https://login.microsoftonline.com/<tenant>/v2.0
    authorization_endpoint: https://login.microsoftonline.com/<tenant>/oauth2/v2.0/authorize
    token_endpoint: https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token
    user_info_endpoint: https://graph.microsoft.com/oidc/userinfo
    client_id: <application id>
    client_secret: {secret: n8n/entra-client-secret}
```

The [`queue-workers`](/shapes#queue-workers) sample is a complete file.

## Which paths stay open {#public-paths}

Production webhooks, forms, waiting webhooks, the MCP server and the health check bypass the wall. The list is in [the deployment options note](/deployment-options-workbook#public-paths). Add your own paths with `auth.public_paths`. The editor, `/rest/*`, test webhooks and `/metrics` stay protected, and `/metrics` answers 404.

## What the rules check {#rules}

- `cloudfront-cognito` needs `ingress.kind: cloudfront` and a domain (`T7`).
- `alb-oidc` needs an `oidc` block, and `ip-allowlist` needs `allowed_cidrs` narrower than `0.0.0.0/0` (`T6`).
- A wall on an ALB needs HTTPS: a domain and a certificate.

For an existing Cognito pool, the app client needs no secret and `https://<domain>/_auth/callback` as callback for `cloudfront-cognito`, and a secret and `https://<domain>/oauth2/idpresponse` for `alb-cognito` (finding `C3`).
