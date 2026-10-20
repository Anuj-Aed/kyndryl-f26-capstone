"""Request-header ingress for PortAuth: parse `X-PortAuth-Chain` and `Idempotency-Key`.

This part of the module has no Odoo dependency so it can be unit-tested without Docker.
Error messages name the header but never echo its value.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

try:
    from . import chain_header
except ImportError:  # loaded as a top-level module, outside the Odoo addon package
    import chain_header

CHAIN_HEADER = "X-PortAuth-Chain"
KEY_HEADER = "Idempotency-Key"
MAX_HEADER_BYTES = 32 * 1024
MAX_KEY_LENGTH = 128
AGENT_GROUP = "portauth_odoo.group_portauth_agent"

_BASE64URL = re.compile(r"[A-Za-z0-9_-]*")
_KEY = re.compile(rf"[\x21-\x7e]{{1,{MAX_KEY_LENGTH}}}")


@dataclass(frozen=True)
class PortAuthHeaders:
    chain: tuple[str, ...]
    raw_chain: str
    idempotency_key: str


class IngressError(ValueError):
    """The request's PortAuth headers are absent or malformed."""


def _get(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def parse_headers(headers: Mapping[str, str]) -> PortAuthHeaders:
    raw_chain = _get(headers, CHAIN_HEADER)
    if not raw_chain:
        raise IngressError(f"{CHAIN_HEADER} missing")
    if len(raw_chain) > MAX_HEADER_BYTES:
        raise IngressError(f"{CHAIN_HEADER} exceeds {MAX_HEADER_BYTES} bytes")

    key = _get(headers, KEY_HEADER)
    if not key:
        raise IngressError(f"{KEY_HEADER} missing")
    if not _KEY.fullmatch(key):
        raise IngressError(f"{KEY_HEADER} invalid")

    if not _BASE64URL.fullmatch(raw_chain):
        raise IngressError(f"{CHAIN_HEADER} is not base64url")
    try:
        chain = chain_header.decode_chain(raw_chain)
    except (ValueError, RecursionError):
        raise IngressError(f"{CHAIN_HEADER} is not a JSON array of strings") from None
    if not chain:
        raise IngressError(f"{CHAIN_HEADER} is empty")

    return PortAuthHeaders(chain=tuple(chain), raw_chain=raw_chain, idempotency_key=key)
