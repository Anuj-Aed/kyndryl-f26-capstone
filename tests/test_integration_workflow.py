import re
import unittest
from pathlib import Path

from scripts.check_pins import check_repository

WORKFLOW = Path(".github/workflows/integration.yml")


def _text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _upload_block(text: str) -> str:
    match = re.search(r"- name: Upload public reports\n(.*?)(?=\n      - name: |\Z)", text, re.DOTALL)
    if match is None:
        raise AssertionError("workflow has no 'Upload public reports' step")
    return match.group(1)


class IntegrationWorkflowTests(unittest.TestCase):
    def test_uploads_exclude_private_runtime_files(self):
        paths = re.findall(r"^\s+\.portauth/\S+$", _upload_block(_text()), re.MULTILINE)
        self.assertTrue(paths)
        for path in paths:
            self.assertRegex(path.strip(), r"^\.portauth/simulation/\*/(summary\.md|results\.csv)$")

    def test_upload_runs_always_and_tolerates_missing_files(self):
        block = _upload_block(_text())
        self.assertIn("if: always()", block)
        self.assertIn("if-no-files-found: ignore", block)
        self.assertRegex(block, r"actions/upload-artifact@[0-9a-f]{40} # v4\.6\.2")

    def test_upload_includes_the_hidden_portauth_directory(self):
        self.assertIn("include-hidden-files: true", _upload_block(_text()))

    def test_every_step_that_sources_the_integration_env_masks_the_admin_key(self):
        steps = re.split(r"\n      - name: ", _text())
        sourcing = [step for step in steps if "source .portauth/integration.env" in step]
        self.assertGreaterEqual(len(sourcing), 4)
        mask = 'echo "::add-mask::$PORTAUTH_FINANCE_ADMIN_KEY"'
        for step in sourcing:
            self.assertIn(mask, step)
            self.assertLess(step.index("source .portauth/integration.env"), step.index(mask))
            self.assertLess(step.index(mask), step.index(".venv/bin/python"))

    def test_dependency_check_step_names_what_it_needs(self):
        self.assertIn(
            "name: Check integration providers", _text())

    def test_no_step_hides_failures(self):
        text = _text()
        self.assertNotIn("continue-on-error", text)
        self.assertNotIn("|| true", text)

    def test_runs_each_acceptance_target_and_verifies_it(self):
        text = _text()
        for needle in (
            "scripts.integration_env --check",
            "scripts/setup_integrated_stack.sh",
            "simulation.run --scenario S01",
            "simulation.tests.live_deny_suite",
            "simulation.run --suite full",
            "simulation.tests.live_security_suite",
        ):
            self.assertIn(needle, text)
        self.assertEqual(text.count("scripts.verify_live_run"), 3)

    def test_triggers_permissions_and_job_shape(self):
        text = _text()
        self.assertIn("name: PortAuth live integration", text)
        for trigger in ("pull_request:", "push:", "branches: [main]", "workflow_dispatch:"):
            self.assertIn(trigger, text)
        self.assertRegex(text, r"permissions:\n  contents: read")
        self.assertIn("live-acceptance:", text)
        self.assertIn("timeout-minutes: 30", text)
        self.assertIn("python-version: '3.11'", text)

    def test_steps_run_in_acceptance_order(self):
        text = _text()
        markers = [
            "scripts.integration_env --check",
            "scripts/setup_integrated_stack.sh",
            "simulation.run --scenario S01",
            "simulation.tests.live_deny_suite",
            "simulation.run --suite full",
            "simulation.tests.live_security_suite",
            "name: Upload public reports",
            "docker compose --profile guard-demo --profile brenner down --volumes",
        ]
        positions = [text.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))

    def test_stack_teardown_always_runs(self):
        text = _text()
        index = text.index("docker compose --profile guard-demo --profile brenner down --volumes")
        self.assertIn("if: always()", text[text.rindex("- name:", 0, index):index])

    def test_pin_policy_covers_new_workflow(self):
        check_repository()


if __name__ == "__main__":
    unittest.main()
