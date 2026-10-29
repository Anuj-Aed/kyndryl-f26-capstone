import tempfile
import unittest
from pathlib import Path

from scripts.check_pins import PinPolicyError, check_repository, validate_image_reference


class PinPolicyTests(unittest.TestCase):
    def test_current_repository_is_fully_pinned(self):
        check_repository()

    def test_rejects_untagged_and_floating_image_references(self):
        for reference in ("postgres:16", "postgres:latest@sha256:" + "a" * 64):
            with self.subTest(reference=reference), self.assertRaises(PinPolicyError):
                validate_image_reference(reference, "test")

    def test_rejects_malformed_digest(self):
        with self.assertRaisesRegex(PinPolicyError, "64 lowercase"):
            validate_image_reference("postgres:16@sha256:deadbeef", "test")

    def test_rejects_compose_image_without_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docker").mkdir()
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / "docker-compose.yml").write_text(
                "x-portauth-source:\n  commit: &portauth-commit " + "a" * 40 + "\n"
                "services:\n  db:\n    image: postgres:16\n"
                "  issuer:\n    build:\n      args:\n        PORTAUTH_SOURCE_COMMIT: *portauth-commit\n",
                encoding="utf-8",
            )
            (root / "docker" / "issuer.Dockerfile").write_text(
                'ARG PORTAUTH_SOURCE_COMMIT\nLABEL org.opencontainers.image.revision="${PORTAUTH_SOURCE_COMMIT}"\nFROM node:20@sha256:'  + "b" * 64 + "\n",
                encoding="utf-8",
            )
            (root / "docker" / "engine.Dockerfile").write_text(
                'ARG PORTAUTH_SOURCE_COMMIT\nLABEL org.opencontainers.image.revision="${PORTAUTH_SOURCE_COMMIT}"\nFROM node:20@sha256:'  + "b" * 64 + "\n",
                encoding="utf-8",
            )
            (root / "docker" / "portauth").mkdir()
            (root / "docker" / "portauth" / "source.sha256").write_text(
                "c" * 64 + "  source.js\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(PinPolicyError, "image must include"):
                check_repository(root)

    def test_rejects_action_ref_not_pinned_to_full_sha(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docker").mkdir()
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / "docker-compose.yml").write_text(
                "x-portauth-source:\n  commit: &portauth-commit " + "a" * 40 + "\n"
                "services:\n  db:\n    image: postgres:16@sha256:" + "b" * 64 + "\n"
                "  issuer:\n    build:\n      args:\n        PORTAUTH_SOURCE_COMMIT: *portauth-commit\n",
                encoding="utf-8",
            )
            for name in ("issuer", "engine"):
                (root / "docker" / f"{name}.Dockerfile").write_text(
                    'ARG PORTAUTH_SOURCE_COMMIT\nLABEL org.opencontainers.image.revision="${PORTAUTH_SOURCE_COMMIT}"\nFROM node:20@sha256:'  + "b" * 64 + "\n",
                    encoding="utf-8",
                )
            (root / "docker" / "portauth").mkdir()
            (root / "docker" / "portauth" / "source.sha256").write_text(
                "c" * 64 + "  source.js\n", encoding="utf-8"
            )
            (root / ".github" / "workflows" / "test.yml").write_text(
                "steps:\n  - uses: actions/checkout@v4\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(PinPolicyError, "full commit SHA"):
                check_repository(root)


if __name__ == "__main__":
    unittest.main()
