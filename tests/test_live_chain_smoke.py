import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from portauth_chain.fixtures import DENY_FIXTURES
from portauth_chain.keys import KEY_NAMES, generate_private_jwk, kid_for
from portauth_chain.profiles import AGENTS, AuthorizationContext, root_claims
from portauth_chain.tokens import sign
from scripts import live_chain_smoke


class LiveChainSmokeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.ctx = AuthorizationContext("PO-1", "12", 50.0, "USD")
        self.keys = {name: generate_private_jwk(kid_for(name)) for name in KEY_NAMES}
        self.root = sign(root_claims(self.ctx, self.now), self.keys["buyer_issuer"])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root_path = Path(self.temp.name) / "root.jwt"
        self.scenario_path = Path(self.temp.name) / "scenario.json"
        self.root_path.write_text(self.root, encoding="utf-8")
        self.scenario_path.write_text(
            json.dumps(
                {
                    "authorizationContext": {
                        "poId": self.ctx.po_id,
                        "lineId": self.ctx.line_id,
                        "originalPrice": self.ctx.original_price,
                        "currency": self.ctx.currency,
                    }
                }
            ),
            encoding="utf-8",
        )

    def invoke(self, results):
        args = ["--root", str(self.root_path), "--scenario", str(self.scenario_path)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(live_chain_smoke, "load_private_jwk", side_effect=self.keys.__getitem__), \
             patch.object(live_chain_smoke, "build_valid_chain", return_value=["root", "d1", "d2", "d3"]) as build, \
             patch.object(live_chain_smoke, "_evaluate", side_effect=results) as evaluate, \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = live_chain_smoke.main(args)
        return code, stdout.getvalue(), stderr.getvalue(), build, evaluate

    def test_requires_live_allow_then_every_full_deny_fixture(self):
        results = [SimpleNamespace(allowed=True, decision_id="allow-audit", error=None)]
        results.extend(
            SimpleNamespace(allowed=False, decision_id=f"audit-{index}", error=fixture.expected_error)
            for index, fixture in enumerate(DENY_FIXTURES)
        )

        code, stdout, stderr, build, evaluate = self.invoke(results)

        self.assertEqual(code, 0, stderr)
        self.assertEqual(build.call_count, 1)
        self.assertEqual(evaluate.call_count, len(DENY_FIXTURES) + 1)
        self.assertIn(f"rejected all {len(DENY_FIXTURES)} WBS deny fixtures", stdout)

    def test_wrong_live_denial_reason_fails_immediately(self):
        results = [
            SimpleNamespace(allowed=True, decision_id="allow-audit", error=None),
            SimpleNamespace(allowed=False, decision_id="audit-1", error="permission_denied"),
        ]

        code, _, stderr, _, evaluate = self.invoke(results)

        self.assertEqual(code, 1)
        self.assertIn(DENY_FIXTURES[0].expected_error, stderr)
        self.assertEqual(evaluate.call_count, 2)

    def test_wrong_root_subject_fails_before_live_evaluation(self):
        claims = root_claims(self.ctx, self.now)
        claims["sub"] = "not-the-coordinator"
        wrong_root = sign(claims, self.keys["buyer_issuer"])
        self.root_path.write_text(wrong_root, encoding="utf-8")

        code, _, stderr, _, evaluate = self.invoke([])

        self.assertEqual(code, 1)
        self.assertIn("root subject is not the coordinator", stderr)
        evaluate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
