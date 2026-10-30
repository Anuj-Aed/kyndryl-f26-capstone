import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

from scripts.run_all_tests import ROOT, SuiteFailure, mounted_checkout_matches, native_summary_ok, run_stage


class AllRunnerTests(unittest.TestCase):
    def test_odoo_zero_tests_missing_summary_and_failures_never_count_as_acceptance(self):
        for output in ('', '0 failed, 0 error(s) of 0 tests', '1 failed, 0 error(s) of 12 tests',
                       '0 failed, 1 error(s) of 12 tests'):
            with self.subTest(output=output):
                self.assertFalse(native_summary_ok(output))
        self.assertTrue(native_summary_ok('0 failed, 0 error(s) of 14 tests'))

    def test_mount_source_matches_only_this_checkout(self):
        self.assertTrue(mounted_checkout_matches(str(ROOT / 'custom_addons')))
        # Docker Desktop on Windows reports bind sources with forward slashes.
        self.assertTrue(mounted_checkout_matches((ROOT / 'custom_addons').as_posix()))
        self.assertFalse(mounted_checkout_matches(str(ROOT.parent / 'another-checkout' / 'custom_addons')))

    @unittest.skipIf(sys.platform == 'win32', 'the /host_mnt prefix only wraps POSIX host paths')
    def test_docker_desktop_mount_prefix_matches_only_this_checkout(self):
        self.assertTrue(mounted_checkout_matches('/host_mnt' + str(ROOT / 'custom_addons')))
        self.assertFalse(mounted_checkout_matches('/host_mnt/tmp/another-checkout/custom_addons'))

    def test_child_failure_cannot_be_hidden_by_a_success_message(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
            results = []
            with self.assertRaises(SuiteFailure):
                run_stage('Failure fixture', [sys.executable, '-c', 'print("PASS"); raise SystemExit(7)'],
                          Path(temp), results)
            self.assertEqual(results[0]['exit_code'], 7)
            self.assertFalse(results[0]['passed'])
