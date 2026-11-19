"""Clean-checkout setup must prepare bind sources before invoking Docker."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'POSIX setup script')
class CleanSetupTests(unittest.TestCase):
    def test_first_service_start_has_user_owned_public_bind_and_private_parent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / 'scripts'
            scripts.mkdir()
            shutil.copyfile(Path('scripts/setup_environment.sh'), scripts / 'setup_environment.sh')
            fetch = scripts / 'fetch_portauth.sh'
            fetch.write_text('#!/bin/sh\nexit 0\n')
            fetch.chmod(0o755)
            binaries = root / 'bin'
            binaries.mkdir()
            # Stop at the first service start: this test needs no Docker daemon,
            # network, databases or credentials. Record what Docker would see.
            docker = binaries / 'docker'
            docker.write_text('''#!/bin/sh
if [ "$1 $2" = "compose up" ]; then
  python3 - <<'PROBE'
import json, os
from pathlib import Path
parent, public = Path('.portauth'), Path('.portauth/jwks')
record = {'public_exists': public.is_dir()}
if public.is_dir():
    record.update(owned_by_user=public.stat().st_uid == os.getuid(),
                  public_mode=public.stat().st_mode & 0o777,
                  parent_mode=parent.stat().st_mode & 0o777)
    Path('.portauth/private-probe').write_text('private setup can write')
Path('docker-start-probe.json').write_text(json.dumps(record))
PROBE
  exit 42
fi
exit 0
''')
            docker.chmod(0o755)
            result = subprocess.run(['bash', str(scripts / 'setup_environment.sh')], cwd=root,
                                    env={**os.environ, 'PATH': str(binaries) + os.pathsep + os.environ['PATH']},
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 42, result.stderr)
            observed = json.loads((root / 'docker-start-probe.json').read_text())
            self.assertEqual(observed, {'public_exists': True, 'owned_by_user': True,
                                        'public_mode': 0o755, 'parent_mode': 0o700})
            self.assertTrue((root / '.portauth/private-probe').is_file())

    def test_integrated_stack_prepares_supplier_bind_before_its_first_consumer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / 'scripts'
            scripts.mkdir()
            shutil.copyfile(Path('scripts/setup_integrated_stack.sh'), scripts / 'setup_integrated_stack.sh')
            for name in ('setup_environment.sh', 'setup_guard_demo.sh', 'seed_canonical.sh', 'setup_brenner_odoo.sh'):
                (scripts / name).write_text('#!/bin/sh\n(umask 077; mkdir -p .portauth)\n')
            binaries = root / 'bin'
            binaries.mkdir()
            docker = binaries / 'docker'
            docker.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
if 'up' in sys.argv and 'brenner-jwks' in sys.argv:
    public = Path('.portauth/brenner/jwks')
    record = {'public_exists': public.is_dir()}
    if public.is_dir():
        record.update(owned_by_user=public.stat().st_uid == os.getuid(),
                      public_mode=public.stat().st_mode & 0o777,
                      parent_mode=public.parent.stat().st_mode & 0o777)
    Path('supplier-start-probe.json').write_text(json.dumps(record))
""")
            docker.chmod(0o755)
            python = binaries / 'setup-python'
            python.write_text("""#!/usr/bin/env python3
import sys
from pathlib import Path
if sys.argv[1:3] == ['-m', 'scripts.configure_company_trust']:
    public = Path('.portauth/brenner/jwks')
    # Exercise the exact filesystem operations that failed in hosted CI.
    public.chmod(0o755)
    target = public / 'buyer_issuer.json'
    target.write_text('{}')
    target.chmod(0o644)
""")
            python.chmod(0o755)
            result = subprocess.run(['bash', str(scripts / 'setup_integrated_stack.sh')], cwd=root,
                                    env={**os.environ, 'PATH': str(binaries) + os.pathsep + os.environ['PATH'],
                                         'PORTAUTH_PYTHON': str(python)},
                                    capture_output=True, text=True, timeout=15)
            observed = json.loads((root / 'supplier-start-probe.json').read_text())
            self.assertEqual(observed, {'public_exists': True, 'owned_by_user': True,
                                        'public_mode': 0o755, 'parent_mode': 0o700})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / '.portauth/brenner/jwks/buyer_issuer.json').stat().st_mode & 0o777, 0o644)
