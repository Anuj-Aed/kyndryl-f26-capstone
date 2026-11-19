import contextlib
import io
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from portauth_chain import profiles
from scripts import integration_env
from scripts.integration_env import BRIDGE, MissingDependency, check_dependencies, main, resolve_configuration

TABLE = {
    "finance": ("preflight", "prepare", "snapshot"),
    "evidence": ("preflight", "resolve_action", "snapshot", "export_evidence"),
    "vendor": ("preflight", "prepare", "vendor_request", "resolve_action", "snapshot", "export_evidence"),
}
FINANCE = "simulation.finance_provider"
EVIDENCE = "fake_evidence_provider"
VENDOR = "fake_vendor_provider"
COMPOSE = "services:\n" + "".join(f"  {name}:\n    image: x\n" for name in (
    "odoo", "brenner-db", "brenner-jwks", "brenner-engine"))
SETUP_KEY = "finance-setup-key-123"


def _module(name, helpers):
    module = types.ModuleType(name)
    for helper in helpers:
        setattr(module, helper, lambda *args, **kwargs: {})
    return module


def _d2_with_bill_id(d1, now, *, bill_id=None):
    return {}


class IntegrationEnvTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def populate(self, *, agents=True, compose=COMPOSE):
        (self.root / "scripts").mkdir(exist_ok=True)
        (self.root / "scripts" / "seed_canonical.sh").write_text("#!/bin/sh\n")
        (self.root / "scripts" / "configure_company_trust.py").write_text("")
        (self.root / "docker-compose.yml").write_text(compose)
        (self.root / "docker-compose.brenner-odoo.yml").write_text("services:\n  brenner-odoo:\n    image: x\n")
        if agents:
            (self.root / ".portauth").mkdir(exist_ok=True)
            (self.root / ".portauth" / "odoo-agents.json").write_text(json.dumps({"setup_key": SETUP_KEY}))

    def install_fakes(self, *, vendor_name=VENDOR, vendor_helpers=TABLE["vendor"]):
        modules = {
            BRIDGE: types.SimpleNamespace(PROVIDERS=TABLE),
            FINANCE: _module(FINANCE, TABLE["finance"]),
            EVIDENCE: _module(EVIDENCE, TABLE["evidence"]),
            vendor_name: _module(vendor_name, vendor_helpers),
        }
        patcher = mock.patch.dict("sys.modules", modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(profiles, "d2_claims", _d2_with_bill_id)
        patcher.start()
        self.addCleanup(patcher.stop)

    def environment(self, vendor=VENDOR, **extra):
        return {"PORTAUTH_SIMULATION_EVIDENCE_PROVIDER": EVIDENCE,
                "PORTAUTH_SIMULATION_VENDOR_PROVIDER": vendor, **extra}

    def run_main(self, argv, environ):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(integration_env, "ROOT", self.root), \
                mock.patch.dict(os.environ, environ, clear=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_reports_every_missing_owner_at_once(self):
        with mock.patch.dict("sys.modules", {BRIDGE: None}), mock.patch.object(integration_env, "KNOWN_PROVIDERS", {"finance": FINANCE}):
            owners = {m.owner for m in check_dependencies(self.root, {})}
        self.assertEqual(owners, {"Person 1", "Person 2", "Person 3", "Person 4"})

    def test_main_check_exits_2_and_names_owner(self):
        with mock.patch.dict("sys.modules", {BRIDGE: None}):
            code, _, stderr = self.run_main(["--check"], {})
        self.assertEqual(code, 2)
        self.assertIn("Person 4", stderr)

    def test_main_check_passes_when_complete_without_agents_file(self):
        self.populate(agents=False)
        self.install_fakes()
        code, stdout, _ = self.run_main(["--check"], self.environment())
        self.assertEqual(code, 0, stdout)

    def test_provider_missing_helper_is_reported(self):
        self.populate()
        self.install_fakes(vendor_helpers=[h for h in TABLE["vendor"] if h != "vendor_request"])
        missing = check_dependencies(self.root, self.environment())
        self.assertIn("vendor_request", " ".join(m.detail for m in missing))
        self.assertEqual({m.owner for m in missing}, {"Person 4"})

    def test_helper_names_come_from_the_bridge_table(self):
        self.populate()
        self.install_fakes()
        bridge = types.SimpleNamespace(PROVIDERS={**TABLE, "finance": TABLE["finance"] + ("brand_new",)})
        with mock.patch.dict("sys.modules", {BRIDGE: bridge}):
            missing = check_dependencies(self.root, self.environment())
        self.assertEqual([m.owner for m in missing], ["Person 2"])
        self.assertIn("brand_new", missing[0].detail)

    def test_bridge_without_providers_table_is_person_1(self):
        self.populate()
        self.install_fakes()
        with mock.patch.dict("sys.modules", {BRIDGE: types.SimpleNamespace()}):
            missing = check_dependencies(self.root, self.environment())
        self.assertEqual([m.owner for m in missing], ["Person 1"])

    def test_missing_provider_variable_names_variable_and_owner(self):
        self.populate()
        self.install_fakes()
        with mock.patch.object(integration_env, "KNOWN_PROVIDERS", {"finance": FINANCE}):
            missing = check_dependencies(self.root, {})
        self.assertEqual({m.owner for m in missing}, {"Person 3", "Person 4"})
        details = " ".join(m.detail for m in missing)
        self.assertIn("PORTAUTH_SIMULATION_EVIDENCE_PROVIDER", details)
        self.assertIn("PORTAUTH_SIMULATION_VENDOR_PROVIDER", details)

    def test_d2_claims_without_bill_id_is_person_2(self):
        self.populate()
        self.install_fakes()
        with mock.patch.object(profiles, "d2_claims", lambda d1, now: {}):
            missing = check_dependencies(self.root, self.environment())
        self.assertEqual([m.owner for m in missing], ["Person 2"])
        self.assertIn("bill_id", missing[0].detail)

    def test_missing_compose_services_and_setup_are_person_4(self):
        self.populate(compose="services:\n  brenner-db:\n    image: x\n")
        (self.root / "docker-compose.brenner-odoo.yml").unlink()
        self.install_fakes()
        missing = check_dependencies(self.root, self.environment())
        self.assertEqual({m.owner for m in missing}, {"Person 4"})
        details = " ".join(m.detail for m in missing)
        for name in ("brenner-engine", "brenner-jwks", "supplier Odoo"):
            self.assertIn(name, details)

    def test_complete_configuration_is_written_owner_only(self):
        self.populate()
        self.install_fakes()
        path = self.root / ".portauth" / "integration.env"
        code, _, stderr = self.run_main(["--write", str(path)], self.environment())
        self.assertEqual(code, 0, stderr)
        text = path.read_text()
        self.assertIn("export PORTAUTH_SIMULATION_BRIDGE='simulation.wbs_bridge'", text)
        self.assertIn("export PORTAUTH_SIMULATION_FINANCE_PROVIDER='simulation.finance_provider'", text)
        self.assertIn(f"export PORTAUTH_SIMULATION_EVIDENCE_PROVIDER='{EVIDENCE}'", text)
        self.assertIn(f"export PORTAUTH_SIMULATION_VENDOR_PROVIDER='{VENDOR}'", text)
        self.assertIn("export PORTAUTH_ODOO_URL='http://127.0.0.1:8069'", text)
        self.assertIn("export PORTAUTH_BRENNER_URL='http://127.0.0.1:8070'", text)
        self.assertIn("export PORTAUTH_ODOO_DATABASE='portauth_test'", text)
        self.assertIn("export PORTAUTH_ENGINE_URL='http://127.0.0.1:3200'", text)
        self.assertIn("export PORTAUTH_BRENNER_ENGINE_URL='http://127.0.0.1:3400'", text)
        self.assertIn(f"export PORTAUTH_FINANCE_ADMIN_KEY='{SETUP_KEY}'", text)
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_default_write_path_is_under_dot_portauth(self):
        self.populate()
        self.install_fakes()
        code, _, stderr = self.run_main(["--write"], self.environment())
        self.assertEqual(code, 0, stderr)
        self.assertTrue((self.root / ".portauth" / "integration.env").is_file())

    def test_environment_overrides_defaults(self):
        self.populate()
        self.install_fakes()
        config = resolve_configuration(self.root, self.environment(PORTAUTH_ENGINE_URL="http://engine:3200"))
        self.assertEqual(config["PORTAUTH_ENGINE_URL"], "http://engine:3200")

    def test_missing_agents_file_is_person_2_and_writes_nothing(self):
        self.populate(agents=False)
        self.install_fakes()
        path = self.root / "out.env"
        code, _, stderr = self.run_main(["--write", str(path)], self.environment())
        self.assertEqual(code, 2)
        self.assertIn("Person 2", stderr)
        self.assertIn("seed_canonical.sh", stderr)
        self.assertFalse(path.exists())

    def test_missing_or_blank_setup_key_is_person_2(self):
        self.populate()
        self.install_fakes()
        for content in ("{}", '{"setup_key": ""}', "not json"):
            (self.root / ".portauth" / "odoo-agents.json").write_text(content)
            with self.assertRaises(MissingDependency) as caught:
                resolve_configuration(self.root, self.environment())
            self.assertEqual(caught.exception.owner, "Person 2")
            self.assertIn("seed_canonical.sh", caught.exception.detail)

    def test_rejects_unsafe_configuration_values(self):
        self.populate()
        self.install_fakes()
        path = self.root / "out.env"
        code, _, _ = self.run_main(["--write", str(path)], self.environment(vendor="x'; rm -rf /"))
        self.assertEqual(code, 2)
        self.assertFalse(path.exists())

    def test_rejects_unsafe_url_value(self):
        self.populate()
        self.install_fakes()
        path = self.root / "out.env"
        code, _, _ = self.run_main(["--write", str(path)], self.environment(PORTAUTH_ODOO_URL="http://x'$(id)"))
        self.assertEqual(code, 2)
        self.assertFalse(path.exists())

    def test_rejects_unsafe_setup_key(self):
        self.populate()
        self.install_fakes()
        (self.root / ".portauth" / "odoo-agents.json").write_text(json.dumps({"setup_key": "a'b"}))
        path = self.root / "out.env"
        self.assertEqual(self.run_main(["--write", str(path)], self.environment())[0], 2)
        self.assertFalse(path.exists())

    def test_never_writes_a_test_double_module(self):
        name = "simulation.tests.fake_vendor"
        self.populate()
        self.install_fakes(vendor_name=name)
        path = self.root / "out.env"
        code, _, stderr = self.run_main(["--write", str(path)], self.environment(vendor=name))
        self.assertEqual(code, 2)
        self.assertIn("test double", stderr)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
