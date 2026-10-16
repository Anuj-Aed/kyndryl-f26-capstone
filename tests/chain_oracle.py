"""Test-only offline stand-in for PortAuth's chain verification.

Returns the error code PortAuth's engine would give a chain, in the engine's
order of checks, so fixtures can be proven to fail for their stated reason
without a running stack. Production code calls the real verifier instead.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Mapping, Optional

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.attenuation import check_attenuation
from portauth_chain.header import MAX_CHAIN_HEADER_BYTES, encode_chain
from portauth_chain.profiles import KNOWN_CONSTRAINT_TYPES


def diagnose(
    credentials: list[str],
    public_jwks: Mapping[str, dict[str, Any]],
    audience: str,
    now: datetime,
) -> Optional[str]:
    if len(encode_chain(credentials).encode("ascii")) > MAX_CHAIN_HEADER_BYTES:
        return "chain_too_large"

    parent: Optional[dict[str, Any]] = None
    for index, token in enumerate(credentials):
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except jwt.DecodeError:
            return "credential_incomplete"

        public = public_jwks.get(claims.get("iss"))
        if public is None:
            return "issuer_untrusted" if index == 0 else "delegation_chain_broken"
        try:
            jwt.decode(
                token,
                key=ECAlgorithm.from_jwk(json.dumps(public)),
                algorithms=["ES256"],
                options={"verify_exp": False, "verify_nbf": False, "verify_aud": False, "verify_iat": False},
            )
        except jwt.InvalidSignatureError:
            return "signature_invalid"

        timestamp = now.timestamp()
        if claims.get("nbf", 0) > timestamp or claims.get("exp", float("inf")) <= timestamp:
            return "credential_expired"

        aud = claims.get("aud")
        if aud is not None and audience not in (aud if isinstance(aud, list) else [aud]):
            return "audience_mismatch"

        if parent is not None:
            if claims["iss"] != parent["sub"] or claims.get("delegatedFrom") != parent["jti"]:
                return "delegation_chain_broken"
            if check_attenuation(parent, claims):
                return "delegation_widened"
        parent = claims

    if parent is not None and any(c["type"] not in KNOWN_CONSTRAINT_TYPES for c in parent["constraints"]):
        return "constraint_unknown"
    return None
