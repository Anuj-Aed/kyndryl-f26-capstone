"""Fail-closed bridge/provider configuration for the combined live stack (W3.7).

`--check` reports every missing owner dependency without needing a running stack.
`--write` additionally reads the finance setup credential and emits an owner-only
`export NAME='value'` file for the simulation runner and the live verifier.
Provider `preflight()` is never called here; that stays the runner's job.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = "simulation.wbs_bridge"
KNOWN_PROVIDERS = {"finance": "simulation.finance_provider", "evidence": "simulation.evidence_provider", "vendor": "simulation.vendor_provider"}
PROVIDER_OWNERS = {"finance": "Person 2", "evidence": "Person 3", "vendor": "Person 4"}
BRENNER_SERVICES = ("brenner-engine", "brenner-db", "brenner-jwks")
DEFAULT_OUTPUT = Path(".portauth") / "integration.env"
AGENTS_FILE = Path(".portauth") / "odoo-agents.json"
# Compose publishes ports on 127.0.0.1 only. "localhost" tries ::1 first, which
# Windows retries for ~2 s per connection before falling back to IPv4.
DEFAULTS = {
    "PORTAUTH_ODOO_URL": "http://127.0.0.1:8069",
    "PORTAUTH_BRENNER_URL": "http://127.0.0.1:8070",
    "PORTAUTH_ODOO_DATABASE": "portauth_test",
    "PORTAUTH_ENGINE_URL": "http://127.0.0.1:3200",
    "PORTAUTH_BRENNER_ENGINE_URL": "http://127.0.0.1:3400",
}
SAFE_VALUE = re.compile(r"[A-Za-z0-9_.:/=+-]+")
MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


class MissingDependency(RuntimeError):
    def __init__(self, owner: str, detail: str):
        super().__init__(f"{owner}: {detail}")
        self.owner = owner
        self.detail = detail


class UnsafeConfiguration(ValueError):
    """A configuration value cannot be written to a sourced shell file."""


def _provider_variable(kind: str) -> str:
    return f"PORTAUTH_SIMULATION_{kind.upper()}_PROVIDER"


def _load_bridge_table() -> tuple[dict[str, tuple[str, ...]] | None, MissingDependency | None]:
    try:
        bridge = importlib.import_module(BRIDGE)
    except Exception as error:
        return None, MissingDependency("Person 1", f"{BRIDGE} cannot be imported ({type(error).__name__}); it is not yet published")
    table = getattr(bridge, "PROVIDERS", None)
    if not isinstance(table, Mapping) or not all(kind in table for kind in PROVIDER_OWNERS):
        return None, MissingDependency("Person 1", f"{BRIDGE} does not expose a PROVIDERS table for finance, evidence and vendor")
    return {kind: tuple(table[kind]) for kind in PROVIDER_OWNERS}, None


def provider_name(kind: str, environ: Mapping[str, str]) -> str | None:
    return environ.get(_provider_variable(kind)) or KNOWN_PROVIDERS.get(kind)


def _check_provider(kind: str, environ: Mapping[str, str], helpers: Sequence[str] | None) -> MissingDependency | None:
    owner, variable = PROVIDER_OWNERS[kind], _provider_variable(kind)
    unpublished = f"set {variable} (not yet published by {owner})"
    name = provider_name(kind, environ)
    if not name:
        return MissingDependency(owner, unpublished)
    if not MODULE_NAME.fullmatch(name):
        return MissingDependency(owner, f"{variable} is not a plain module name")
    if "tests" in name.split("."):
        return MissingDependency(owner, f"{variable}={name} is a test double; live runs never use one")
    try:
        module = importlib.import_module(name)
    except Exception as error:
        return MissingDependency(owner, f"{variable}={name} cannot be imported ({type(error).__name__}); {unpublished}")
    if helpers is None:
        return None
    absent = [helper for helper in helpers if not callable(getattr(module, helper, None))]
    if absent:
        return MissingDependency(owner, f"{name} lacks callable helpers {', '.join(absent)}; {unpublished}")
    return None


def _check_d2_claims() -> MissingDependency | None:
    try:
        from portauth_chain import profiles

        inspect.signature(profiles.d2_claims).bind({}, datetime.now(timezone.utc), bill_id="1")
    except Exception as error:
        return MissingDependency("Person 2", f"portauth_chain.profiles.d2_claims does not accept bill_id= ({type(error).__name__})")
    return None


def _check_compose(root: Path) -> MissingDependency | None:
    try:
        text = (root / "docker-compose.yml").read_text(encoding="utf-8")
    except OSError:
        return MissingDependency("Person 4", "docker-compose.yml is unreadable")
    absent = [name for name in BRENNER_SERVICES if not re.search(rf"^  {re.escape(name)}:", text, re.MULTILINE)]
    if absent:
        return MissingDependency("Person 4", f"docker-compose.yml does not define services {', '.join(absent)}")
    return None


def check_dependencies(root: Path = ROOT, environ: Mapping[str, str] = os.environ) -> list[MissingDependency]:
    missing: list[MissingDependency] = []
    table, bridge_problem = _load_bridge_table()
    if bridge_problem:
        missing.append(bridge_problem)
    if problem := _check_d2_claims():
        missing.append(problem)
    if not (root / "scripts" / "seed_canonical.sh").is_file():
        missing.append(MissingDependency("Person 2", "scripts/seed_canonical.sh is missing"))
    for kind in PROVIDER_OWNERS:
        if problem := _check_provider(kind, environ, table[kind] if table else None):
            missing.append(problem)
    if problem := _check_compose(root):
        missing.append(problem)
    if not (root / "docker-compose.brenner-odoo.yml").is_file():
        missing.append(MissingDependency("Person 4", "supplier Odoo Compose file is missing"))
    return missing


def _finance_admin_key(root: Path) -> str:
    where = f"{AGENTS_FILE.as_posix()} with setup_key; run scripts/seed_canonical.sh"
    try:
        agents = json.loads((root / AGENTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise MissingDependency("Person 2", f"missing or unreadable {where}") from None
    key = agents.get("setup_key") if isinstance(agents, dict) else None
    if not isinstance(key, str) or not key:
        raise MissingDependency("Person 2", f"no setup_key in {where}")
    return key


def resolve_configuration(root: Path, environ: Mapping[str, str]) -> dict[str, str]:
    missing = check_dependencies(root, environ)
    if missing:
        raise missing[0]
    configuration = {"PORTAUTH_SIMULATION_BRIDGE": BRIDGE}
    for kind in PROVIDER_OWNERS:
        configuration[_provider_variable(kind)] = provider_name(kind, environ)
    for name, default in DEFAULTS.items():
        configuration[name] = environ.get(name) or default
    configuration["PORTAUTH_FINANCE_ADMIN_KEY"] = _finance_admin_key(root)
    for name, value in configuration.items():
        if not SAFE_VALUE.fullmatch(value):
            raise UnsafeConfiguration(f"{name} contains characters that are not safe to write to a shell file")
    return configuration


def _write_private_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)
    temporary.replace(path)
    path.chmod(0o600)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="report missing owner dependencies (exit 0 or 2)")
    action.add_argument("--write", nargs="?", const="", metavar="PATH",
                        help=f"write the sourced env file (default {DEFAULT_OUTPUT.as_posix()})")
    arguments = parser.parse_args(argv)
    root, environ = ROOT, os.environ
    if arguments.check:
        missing = check_dependencies(root, environ)
        for item in missing:
            print(f"MISSING {item.owner}: {item.detail}", file=sys.stderr)
        if missing:
            return 2
        print("Integration dependencies present.")
        return 0
    try:
        configuration = resolve_configuration(root, environ)
    except (MissingDependency, UnsafeConfiguration) as error:
        print(f"MISSING {error}" if isinstance(error, MissingDependency) else f"UNSAFE {error}", file=sys.stderr)
        return 2
    path = Path(arguments.write) if arguments.write else root / DEFAULT_OUTPUT
    _write_private_text(path, "".join(f"export {name}='{value}'\n" for name, value in configuration.items()))
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
