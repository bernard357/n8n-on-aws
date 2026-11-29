"""The ``<name>-backup-copy`` stack: the vault that receives cross-region copies."""

from __future__ import annotations

from typing import Any

import aws_cdk as cdk
from aws_cdk import aws_backup as backup
from aws_cdk import aws_kms as kms
from constructs import Construct

from ..config.models import Deployment


def needs_backup_copy(d: Deployment) -> bool:
    """True when recovery points are copied to another region."""
    return d.backup.kind == "aws-backup" and d.backup.cross_region is not None


class BackupCopyStack(cdk.Stack):
    """A vault and its key in the copy region. Both are retained on deletion.

    Recovery points live as long as the retention says, whatever happens to the
    stacks: the vault must outlive them, and so must the key that encrypts them.
    """

    kms_key: kms.Key
    vault: backup.BackupVault

    def __init__(
        self, scope: Construct, construct_id: str, d: Deployment, **kwargs: Any
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.kms_key = kms.Key(
            self,
            "Key",
            alias=f"alias/{d.name}-backup-copy",
            description=f"{d.name}: encrypts the cross-region backup copies",
            enable_key_rotation=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
        self.vault = backup.BackupVault(
            self,
            "Vault",
            backup_vault_name=f"{d.name}-copy",
            encryption_key=self.kms_key,
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
