import tempfile
import unittest
from pathlib import Path

from scripts.check_pins import PinPolicyError, check_repository, validate_image_reference

COMMIT = "a" * 40
DIGEST = "b" * 64
PINNED_NODE = f"FROM node:20@sha256:{DIGEST}\n"
PORTAUTH_DOCKERFILE = f"ARG PORTAUTH_SOURCE_COMMIT\n{PINNED_NODE}COPY vendor/portauth /app\n"


def _write_repo(
    root: Path,
    *,
    compose_images=(f"postgres:16@sha256:{DIGEST}",),
    source_commit_args=("*portauth-commit", "*portauth-commit"),
    dockerfiles=None,
    requirements="PyJWT[crypto]==2.10.1\ncryptography==44.0.0\n",
    workflow=None,
    extra_compose=None,
) -> None:
    if dockerfiles is None:
        dockerfiles = {
            "docker/portauth/issuer.Dockerfile": PORTAUTH_DOCKERFILE,
            "docker/portauth/engine.Dockerfile": PORTAUTH_DOCKERFILE,
        }
    compose = f"x-portauth-source:\n  commit: &portauth-commit {COMMIT}\nservices:\n"
    for index, image in enumerate(compose_images):
        compose += f"  svc{index}:\n    image: {image}\n"
    for index, value in enumerate(source_commit_args):
        compose += f"  build{index}:\n    build:\n      args:\n        PORTAUTH_SOURCE_COMMIT: {value}\n"
    files = {
        "docker-compose.yml": compose,
        "docker/portauth/source.sha256": "c" * 64 + "  source.js\n",
        "requirements.txt": requirements,
        **dockerfiles,
        **(extra_compose or {}),
    }
    if workflow is not None:
        files[".github/workflows/test.yml"] = workflow
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


class PinPolicyTests(unittest.TestCase):
    def check(self, **overrides):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write_repo(root, **overrides)
            check_repository(root)

    def test_current_repository_is_fully_pinned(self):
        check_repository()

    def test_rejects_untagged_and_floating_image_references(self):
        for reference in ("postgres:16", "postgres:latest@sha256:" + "a" * 64):
            with self.subTest(reference=reference), self.assertRaises(PinPolicyError):
                validate_image_reference(reference, "test")

    def test_rejects_malformed_digest(self):
        with self.assertRaisesRegex(PinPolicyError, "64 lowercase"):
            validate_image_reference("postgres:16@sha256:deadbeef", "test")

    def test_accepts_baseline_layout(self):
        self.check()

    def test_accepts_w9_layout(self):
        self.check(
            dockerfiles={
                "docker/portauth/issuer.Dockerfile": PORTAUTH_DOCKERFILE,
                "docker/portauth/engine.Dockerfile": PORTAUTH_DOCKERFILE,
                "docker/brenner/engine.Dockerfile": PORTAUTH_DOCKERFILE,
                "docker/brenner/Dockerfile": PINNED_NODE,
            },
            source_commit_args=("*portauth-commit",) * 3,
        )

    def test_rejects_compose_image_without_digest(self):
        with self.assertRaisesRegex(PinPolicyError, "image must include"):
            self.check(compose_images=("postgres:16",))

    def test_rejects_unpinned_base_in_plain_dockerfile(self):
        with self.assertRaisesRegex(PinPolicyError, r"docker[/\\]brenner[/\\]Dockerfile:1"):
            self.check(
                dockerfiles={
                    "docker/portauth/issuer.Dockerfile": PORTAUTH_DOCKERFILE,
                    "docker/brenner/Dockerfile": "FROM odoo:19.0\n",
                }
            )

    def test_rejects_portauth_dockerfile_without_source_arg(self):
        with self.assertRaisesRegex(PinPolicyError, "PORTAUTH_SOURCE_COMMIT"):
            self.check(
                dockerfiles={
                    "docker/portauth/issuer.Dockerfile": PORTAUTH_DOCKERFILE,
                    "docker/brenner/engine.Dockerfile": PINNED_NODE + "COPY vendor/portauth /app\n",
                }
            )

    def test_rejects_literal_source_commit_build_arg(self):
        with self.assertRaisesRegex(PinPolicyError, r"\*portauth-commit"):
            self.check(source_commit_args=("*portauth-commit", COMMIT))

    def test_checks_every_compose_file(self):
        with self.assertRaisesRegex(PinPolicyError, "docker-compose.override.yml"):
            self.check(extra_compose={"docker-compose.override.yml": "services:\n  cache:\n    image: redis:7\n"})

    def test_rejects_unpinned_requirement(self):
        with self.assertRaisesRegex(PinPolicyError, "requirements.txt:1"):
            self.check(requirements="PyJWT[crypto]>=2.10\n")

    def test_rejects_action_ref_not_pinned_to_full_sha(self):
        with self.assertRaisesRegex(PinPolicyError, "full commit SHA"):
            self.check(workflow="steps:\n  - uses: actions/checkout@v4\n")


if __name__ == "__main__":
    unittest.main()
