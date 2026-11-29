"""Resources shared by the ECS and the EKS service stacks: login pool and budget."""

from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_cognito as cognito
from constructs import Construct

from ..config.models import Deployment
from .edge import EDGE_AUTH_CALLBACK


def build_cognito(
    scope: Construct, d: Deployment
) -> tuple[cognito.IUserPool, cognito.IUserPoolClient, cognito.IUserPoolDomain]:
    spec = d.auth.cognito
    if spec.kind == "existing":
        return (
            cognito.UserPool.from_user_pool_id(scope, "Users", spec.user_pool_id),
            cognito.UserPoolClient.from_user_pool_client_id(
                scope, "UsersClient", spec.client_id
            ),
            cognito.UserPoolDomain.from_domain_name(scope, "UsersDomain", spec.domain),
        )
    mfa = {
        "off": cognito.Mfa.OFF,
        "optional": cognito.Mfa.OPTIONAL,
        "required": cognito.Mfa.REQUIRED,
    }[spec.mfa]
    pool = cognito.UserPool(
        scope,
        "Users",
        user_pool_name=f"{d.name}-users",
        self_sign_up_enabled=spec.self_signup,
        sign_in_aliases=cognito.SignInAliases(email=True),
        auto_verify=cognito.AutoVerifiedAttrs(email=True),
        mfa=mfa,
        mfa_second_factor=cognito.MfaSecondFactor(sms=False, otp=True)
        if spec.mfa != "off"
        else None,
        account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
        removal_policy=cdk.RemovalPolicy.DESTROY
        if d.environment == "dev"
        else cdk.RemovalPolicy.RETAIN,
    )
    domain = pool.add_domain(
        "Domain",
        cognito_domain=cognito.CognitoDomainOptions(
            domain_prefix=f"{d.name}-{cdk.Aws.ACCOUNT_ID}"
        ),
    )
    providers = [cognito.UserPoolClientIdentityProvider.COGNITO]
    federation = spec.federation
    identity_provider: Construct | None = None
    if federation.kind == "oidc":
        identity_provider = cognito.UserPoolIdentityProviderOidc(
            scope,
            "Federation",
            user_pool=pool,
            name="corporate",
            client_id=federation.client_id,
            client_secret=cdk.SecretValue.secrets_manager(
                federation.client_secret.secret,
                json_field=federation.client_secret.key,
            ).unsafe_unwrap(),
            issuer_url=federation.issuer,
            scopes=["openid", "email"],
            attribute_mapping=cognito.AttributeMapping(
                email=cognito.ProviderAttribute.other("email")
            ),
        )
        providers.append(cognito.UserPoolClientIdentityProvider.custom("corporate"))
    elif federation.kind == "saml":
        identity_provider = cognito.UserPoolIdentityProviderSaml(
            scope,
            "Federation",
            user_pool=pool,
            name="corporate",
            metadata=cognito.UserPoolIdentityProviderSamlMetadata.url(
                federation.metadata_url
            ),
            attribute_mapping=cognito.AttributeMapping(
                email=cognito.ProviderAttribute.other(
                    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"
                )
            ),
        )
        providers.append(cognito.UserPoolClientIdentityProvider.custom("corporate"))
    if d.auth.mode == "cloudfront-cognito":
        # A public client: the edge function uses PKCE and holds no secret.
        client = pool.add_client(
            "Edge",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
                callback_urls=[f"https://{d.ingress.domain}{EDGE_AUTH_CALLBACK}"],
                logout_urls=[f"https://{d.ingress.domain}/"],
            ),
            supported_identity_providers=providers,
            id_token_validity=cdk.Duration.hours(min(d.auth.session_hours, 24)),
            prevent_user_existence_errors=True,
        )
    else:
        client = pool.add_client(
            "Alb",
            generate_secret=True,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
                callback_urls=[f"https://{d.ingress.domain}/oauth2/idpresponse"],
            ),
            supported_identity_providers=providers,
        )
    if identity_provider is not None:
        client.node.add_dependency(identity_provider)
    for index, email in enumerate(spec.invite):
        cognito.CfnUserPoolUser(
            scope,
            f"Invite{index}",
            user_pool_id=pool.user_pool_id,
            username=email,
            user_attributes=[
                cognito.CfnUserPoolUser.AttributeTypeProperty(
                    name="email", value=email
                ),
                cognito.CfnUserPoolUser.AttributeTypeProperty(
                    name="email_verified", value="true"
                ),
            ],
            desired_delivery_mediums=["EMAIL"],
        )
    return pool, client, domain


def build_budget(scope: Construct, d: Deployment) -> None:
    spec = d.finops.budget
    if spec.monthly_usd is None:
        return
    budgets.CfnBudget(
        scope,
        "Budget",
        budget=budgets.CfnBudget.BudgetDataProperty(
            budget_name=f"{d.name}-monthly",
            budget_type="COST",
            time_unit="MONTHLY",
            budget_limit=budgets.CfnBudget.SpendProperty(
                amount=spec.monthly_usd, unit="USD"
            ),
            cost_filters={"TagKeyValue": [f"user:n8n-on-aws:deployment${d.name}"]},
        ),
        notifications_with_subscribers=[
            budgets.CfnBudget.NotificationWithSubscribersProperty(
                notification=budgets.CfnBudget.NotificationProperty(
                    comparison_operator="GREATER_THAN",
                    notification_type=kind,
                    threshold=threshold,
                    threshold_type="PERCENTAGE",
                ),
                subscribers=[
                    budgets.CfnBudget.SubscriberProperty(
                        address=email, subscription_type="EMAIL"
                    )
                    for email in spec.alert_emails
                ],
            )
            for kind, threshold in (("ACTUAL", 80), ("FORECASTED", 100))
        ]
        if spec.alert_emails
        else None,
    )
