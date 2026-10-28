"""Load and hold an agent's credential chain and signing key."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.attenuation import check_attenuation
from portauth_chain.keys import kid_for, load_private_jwk, public_jwk
from portauth_chain.profiles import AGENTS
from portauth_chain.tokens import decode_unverified


class WalletError(ValueError):
    """The credential chain or signing key cannot be used by this wallet."""


class Wallet:
    """A credential chain held by the agent named by its leaf credential."""

    def __init__(self, chain: list[str], key_name: str, private_jwk: dict[str, Any]) -> None:
        if not chain or any(not isinstance(token, str) or not token.strip() for token in chain):
            raise WalletError("credential chain must contain non-empty JWT strings")
        if key_name not in AGENTS:
            raise WalletError(f"{key_name!r} is not a delegating agent key")
        if not isinstance(private_jwk, dict) or private_jwk.get("kid") != kid_for(key_name):
            raise WalletError(f"signing key does not match the {key_name!r} agent")
        if private_jwk.get("kty") != "EC" or not private_jwk.get("d"):
            raise WalletError("signing key must be an EC private JWK")

        self._chain = list(chain)
        self.key_name = key_name
        self._signing_agent = AGENTS[key_name]
        self._private_jwk = copy.deepcopy(private_jwk)
        self._claims = [self._decode(token) for token in self._chain]
        for parent, child in zip(self._claims, self._claims[1:]):
            self._validate_link(parent, child)
        self.require_signing_identity()

    @classmethod
    def load(
        cls,
        chain_path: str | Path,
        key_name: str,
        environ: Mapping[str, str] | None = None,
    ) -> Wallet:
        """Load a raw JWT, a JSON credential array, or a fixture's credentials object."""
        path = Path(chain_path)
        try:
            contents = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise WalletError(f"cannot read credential chain {path}: {exc}") from exc
        if not contents:
            raise WalletError(f"credential chain {path} is empty")

        try:
            decoded = json.loads(contents)
        except json.JSONDecodeError:
            chain = [contents]
        else:
            if isinstance(decoded, list):
                chain = decoded
            elif isinstance(decoded, dict) and isinstance(decoded.get("credentials"), list):
                chain = decoded["credentials"]
            else:
                raise WalletError("chain file must contain a JWT, a JWT array, or an object with credentials")

        try:
            private_jwk = (
                load_private_jwk(key_name, environ)
                if environ is not None
                else load_private_jwk(key_name)
            )
        except (KeyError, ValueError, RuntimeError) as exc:
            raise WalletError(f"cannot load signing key for {key_name}: {exc}") from exc
        return cls(chain, key_name, private_jwk)

    @property
    def chain(self) -> tuple[str, ...]:
        return tuple(self._chain)

    @property
    def parent_claims(self) -> dict[str, Any]:
        return copy.deepcopy(self._claims[-1])

    @property
    def private_jwk(self) -> dict[str, Any]:
        return copy.deepcopy(self._private_jwk)

    def require_signing_identity(self) -> None:
        """Refuse further delegation after the leaf passes to another agent."""
        if self._claims[-1].get("sub") != self._signing_agent:
            raise WalletError(
                "signing agent does not own the leaf credential; "
                "reload the chain with the leaf owner's key"
            )

    def save(self, chain_path: str | Path) -> Path:
        """Write the full chain as JSON without exposing the signing key."""
        path = Path(chain_path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"credentials": self._chain}, indent=2) + "\n",
                encoding="utf-8",
            )
            path.chmod(0o600)
        except OSError as exc:
            raise WalletError(f"cannot save credential chain {path}: {exc}") from exc
        return path

    def append(self, token: str) -> None:
        self.require_signing_identity()
        child = self._decode(token)
        try:
            header = jwt.get_unverified_header(token)
            if header.get("kid") != self._private_jwk["kid"]:
                raise WalletError("child signing key ID does not match the wallet key")
            jwt.decode(
                token,
                ECAlgorithm.from_jwk(json.dumps(public_jwk(self._private_jwk))),
                algorithms=["ES256"],
                options={
                    "verify_exp": False,
                    "verify_nbf": False,
                    "verify_aud": False,
                    "verify_iat": False,
                },
            )
        except WalletError:
            raise
        except (jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
            raise WalletError(f"child signature does not match the wallet key: {exc}") from exc
        self._validate_link(self.parent_claims, child)
        self._chain.append(token)
        self._claims.append(child)

    @staticmethod
    def _decode(token: str) -> dict[str, Any]:
        try:
            claims = decode_unverified(token)
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise WalletError(f"credential is not a decodable JWT: {exc}") from exc
        if not isinstance(claims, dict):
            raise WalletError("credential JWT payload must be an object")
        return claims

    @staticmethod
    def _validate_link(parent: dict[str, Any], child: dict[str, Any]) -> None:
        if child.get("iss") != parent.get("sub"):
            raise WalletError("child issuer does not match the parent subject")
        if child.get("delegatedFrom") != parent.get("jti"):
            raise WalletError("child delegatedFrom does not match the parent ID")
        if child.get("aud") != parent.get("aud"):
            raise WalletError("child audience does not match the parent")
        try:
            reason = check_attenuation(parent, child)
        except (KeyError, TypeError, ValueError) as exc:
            raise WalletError(f"cannot verify credential attenuation: {exc}") from exc
        if reason:
            raise WalletError(reason)
