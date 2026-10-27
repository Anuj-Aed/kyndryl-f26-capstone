import re
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.keys import (
    KEY_NAMES,
    KeyConfigError,
    encode_env_value,
    env_var,
    generate_key_files,
    generate_private_jwk,
    issuer_key_sql,
    load_private_jwk,
    public_jwk,
)
from portauth_chain.tokens import decode_unverified, sign

REPO_ROOT = Path(__file__).resolve().parent.parent


class KeyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Unix file modes")
    def test_restrictive_umask_keeps_private_keys_secret_and_public_jwks_servable(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.umask(0o077)
            try:
                env_file = generate_key_files(Path(tmp))
            finally:
                os.umask(previous)
            self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((Path(tmp) / "jwks").stat().st_mode), 0o755)
            for name in KEY_NAMES:
                self.assertEqual(stat.S_IMODE((Path(tmp) / "jwks" / f"{name}.json").stat().st_mode), 0o644)

    def setUp(self):
        self.jwk = generate_private_jwk("agent:test#key-1")

    def test_env_roundtrip_loads_same_key(self):
        environ = {env_var("coordinator"): encode_env_value(self.jwk)}
        self.assertEqual(load_private_jwk("coordinator", environ), self.jwk)

    def test_missing_env_var_names_variable(self):
        with self.assertRaisesRegex(KeyConfigError, "PORTAUTH_KEY_AP"):
            load_private_jwk("ap", {})

    def test_garbled_env_value_does_not_echo_value(self):
        environ = {env_var("ap"): "not-base64!!secret"}
        with self.assertRaises(KeyConfigError) as caught:
            load_private_jwk("ap", environ)
        self.assertNotIn("secret", str(caught.exception))

    def test_public_jwk_has_no_private_part(self):
        self.assertIn("d", self.jwk)
        self.assertNotIn("d", public_jwk(self.jwk))

    def test_generate_key_files_writes_five_keys_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            env_file = generate_key_files(out)

            lines = env_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len([l for l in lines if l.startswith("export PORTAUTH_KEY_")]), 5)
            for name in KEY_NAMES:
                self.assertNotIn('"d"', (out / "jwks" / f"{name}.json").read_text(encoding="utf-8"))

            with self.assertRaises(FileExistsError):
                generate_key_files(out)
            generate_key_files(out, force=True)

    def test_signed_token_verifies_with_public_key(self):
        claims = {"iss": "agent:a", "sub": "agent:b", "permissions": [], "constraints": []}
        token = sign(claims, self.jwk)

        key = ECAlgorithm.from_jwk(public_jwk(self.jwk))
        decoded = jwt.decode(token, key=key, algorithms=["ES256"], options={"verify_aud": False})
        self.assertEqual(decoded["sub"], "agent:b")
        self.assertEqual(decode_unverified(token), claims)
        self.assertEqual(jwt.get_unverified_header(token)["kid"], "agent:test#key-1")

    def test_issuer_key_sql_activates_only_this_key(self):
        sql = issuer_key_sql(self.jwk)
        self.assertIn("UPDATE portauth_signing_keys SET active = FALSE", sql)
        self.assertIn("agent:test#key-1", sql)
        for literal in re.findall(r"'(\{.*?\})'", sql):
            self.assertNotIn("'", literal)

    def test_repository_contains_no_private_keys(self):
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.splitlines()
        forbidden = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|PORTAUTH_KEY_[A-Z_]+=|"d"\s*:\s*"')
        offenders = [
            path
            for path in tracked
            if (REPO_ROOT / path).is_file()
            and forbidden.search((REPO_ROOT / path).read_text(encoding="utf-8", errors="ignore"))
        ]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
