import os
import tempfile
import unittest
from pathlib import Path

from portauth_chain.keys import env_var
from scripts.prepare_agent_services import DELEGATING_ROLES, PORTS, ROLES, prepare


class PrepareAgentServicesTests(unittest.TestCase):
    def test_splits_private_keys_and_keeps_them_out_of_client_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key_file = root / "keys.env"
            # The splitter deliberately treats values as opaque base64url data.
            # Do not put even a generated private-JWK-shaped fixture in Git.
            values = {role: "opaque-test-value-" + role for role in DELEGATING_ROLES}
            key_file.write_text("".join(f"export {env_var(role)}='{values[role]}'\n" for role in DELEGATING_ROLES),
                                encoding="utf-8")
            odoo_keys = {role: "odoo-" + role for role in ROLES}
            agents_file = root / "odoo-agents.json"
            agents_file.write_text(json.dumps({"agents": {
                role: {"api_key": odoo_keys[role]} for role in ROLES}}), encoding="utf-8")
            client = prepare(key_file, root / "agents", agents_file)
            public = client.read_text(encoding="utf-8")
            for role in ROLES:
                private = (root / "agents" / f"{role}.env").read_text(encoding="utf-8")
                self.assertIn(odoo_keys[role], private)
                self.assertNotIn(odoo_keys[role], public)
                if role in DELEGATING_ROLES:
                    self.assertIn(values[role], private)
                    self.assertNotIn(values[role], public)
                for other in set(DELEGATING_ROLES) - {role}:
                    self.assertNotIn(values[other], private)
                self.assertIn(f"http://127.0.0.1:{PORTS[role]}", public)
            if os.name == "posix":
                self.assertEqual(client.stat().st_mode & 0o777, 0o600)

    def test_rejects_shell_content_instead_of_sourcing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "keys.env"
            path.write_text(
                "export " + env_var("coordinator") + "='safe'\necho unsafe\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported line"):
                prepare(path, Path(directory) / "agents", Path(directory) / "missing-agents.json")


if __name__ == "__main__":
    unittest.main()
import json
