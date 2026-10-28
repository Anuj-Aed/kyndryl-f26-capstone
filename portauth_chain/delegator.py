"""Mint an attenuated child credential and append it to an agent wallet."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import jwt

from portauth_chain.attenuation import check_attenuation
from portauth_chain.profiles import delegate
from portauth_chain.tokens import sign
from portauth_chain.wallet import Wallet, WalletError


class DelegationError(ValueError):
    """The requested child credential cannot safely be delegated."""


class Delegator:
    def __init__(self, wallet: Wallet) -> None:
        self.wallet = wallet

    def mint_child(
        self,
        child_agent: str,
        permissions: Sequence[str],
        constraints: list[dict[str, Any]],
        now: datetime,
        exp: int | None = None,
    ) -> str:
        """Sign and append a child only when it is no wider than the wallet's leaf."""
        if not isinstance(child_agent, str) or not child_agent.strip():
            raise DelegationError("child agent must be a non-empty string")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise DelegationError("mint time must be timezone-aware")
        if exp is not None and (isinstance(exp, bool) or not isinstance(exp, int)):
            raise DelegationError("child expiry must be an integer timestamp")
        if (
            isinstance(permissions, (str, bytes))
            or not isinstance(permissions, Sequence)
            or any(not isinstance(permission, str) or not permission.strip() for permission in permissions)
        ):
            raise DelegationError("permissions must be a sequence of non-empty strings")
        if not isinstance(constraints, list) or any(not isinstance(item, dict) for item in constraints):
            raise DelegationError("constraints must be a list of constraint objects")
        try:
            self.wallet.require_signing_identity()
        except WalletError as exc:
            raise DelegationError(str(exc)) from exc
        parent = self.wallet.parent_claims
        try:
            child = delegate(parent, child_agent, permissions, constraints, now, exp)
        except (KeyError, TypeError, ValueError) as exc:
            raise DelegationError(f"cannot build child credential: {exc}") from exc

        try:
            reason = check_attenuation(parent, child)
        except (KeyError, TypeError, ValueError) as exc:
            raise DelegationError(f"cannot verify child attenuation: {exc}") from exc
        if reason:
            raise DelegationError(reason)

        try:
            token = sign(child, self.wallet.private_jwk)
            self.wallet.append(token)
        except (KeyError, TypeError, ValueError, jwt.PyJWTError, WalletError) as exc:
            raise DelegationError(f"cannot sign or append child credential: {exc}") from exc
        return token
