"""Run all offline/native test suites and the local live acceptance groups."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


class SuiteFailure(RuntimeError):
    pass


def mounted_checkout_matches(source):
    # Docker Desktop can report a macOS bind source through its VM prefix.
    candidates = [source]
    if source.startswith('/host_mnt/'):
        candidates.append(source[len('/host_mnt'):])
    return any(Path(path).resolve() == (ROOT / 'custom_addons').resolve() for path in candidates)


def existing_service(service):
    ids = subprocess.check_output(['docker', 'ps', '--filter', 'label=com.docker.compose.service=' + service,
                                   '--format', '{{.ID}}'], text=True).split()
    if len(ids) != 1:
        raise SuiteFailure(f'Expected one running {service} service; start the local integrated stack first.')
    data = json.loads(subprocess.check_output(['docker', 'inspect', ids[0]], text=True))[0]
    labels = data['Config']['Labels']
    project = labels['com.docker.compose.project']
    files = labels['com.docker.compose.project.config_files'].split(',')
    if any(not Path(path).is_file() for path in files):
        raise SuiteFailure('The running stack has missing Compose configuration files; restart it from this checkout.')
    mounts = [m.get('Source') for m in data.get('Mounts', []) if m.get('Destination') == '/mnt/extra-addons']
    if len(mounts) != 1 or not mounted_checkout_matches(mounts[0]):
        raise SuiteFailure('The running Odoo stack is mounted from another checkout; use its checkout or restart the stack on this branch.')
    return project, files


def compose(project, files):
    args = ['docker', 'compose', '-p', project]
    for path in files:
        args += ['-f', path]
    return args


def native_summary_ok(output):
    summaries = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', output)
    return bool(summaries) and summaries[-1][0:2] == ('0', '0') and int(summaries[-1][2]) > 0


def run_stage(name, command, directory, results, *, native=False, environ=None):
    print('\n' + '=' * 72 + '\nRUNNING: ' + name + '\n' + '=' * 72, flush=True)
    started = time.monotonic()
    log = directory / (f'{len(results) + 1:02d}-' + re.sub('[^a-z0-9]+', '-', name.lower()).strip('-') + '.log')
    captured = []
    with log.open('w', encoding='utf-8') as stream:
        proc = subprocess.Popen(command, cwd=ROOT, env=os.environ if environ is None else environ, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        try:
            for line in proc.stdout:
                stream.write(line)
                stream.flush()
                print(line, end='', flush=True)
                if native and 'odoo.tests.result' in line:
                    captured.append(line)
            code = proc.wait()
        except BaseException:
            proc.terminate()
            proc.wait(timeout=30)
            raise
        finally:
            proc.stdout.close()
    passed = code == 0 and (not native or native_summary_ok(''.join(captured)))
    results.append({'name': name, 'passed': passed, 'exit_code': code,
                    'seconds': round(time.monotonic() - started, 1), 'log': log.name})
    print(('PASS: ' if passed else 'FAIL: ') + name, flush=True)
    if not passed:
        raise SuiteFailure(name + ' failed. See ' + str(log))


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid4().hex[:6]
    directory = ROOT / '.portauth/test-runs' / run_id
    directory.mkdir(parents=True, mode=0o700)
    results = []
    py = sys.executable
    failure = ''
    try:
        buyer_project, buyer_files = existing_service('odoo')
        vendor_project, vendor_files = existing_service('brenner-odoo')
        # Security acceptance and the buyer test script use the same Compose stack
        # as the already running services, including any local immutable-cache override.
        os.environ['COMPOSE_PROJECT_NAME'] = buyer_project
        os.environ['COMPOSE_FILE'] = os.pathsep.join(buyer_files)
        os.environ['PORTAUTH_SHARED_NETWORK'] = buyer_project + '_default'
        print('Using existing local stack: ' + buyer_project, flush=True)
        print('This suite briefly restarts Caldwell and tests an issuer outage; stop interactive walkthroughs first.', flush=True)
        def stage(name, command, **kwargs):
            run_stage(name, command, directory, results, **kwargs)
        stage('Unit and host contracts', [py, '-m', 'unittest', 'discover', '-s', 'tests', '-v'])
        stage('Simulation and offline integration contracts', [py, '-m', 'unittest', 'discover', '-s', 'simulation/tests', '-v'])
        stage('Dependency and image pin checks', [py, '-m', 'scripts.check_pins'])
        stage('Authorization overhead benchmark', [py, '-m', 'scripts.benchmark_odoo_authorization',
              '--calls', '10', '--warmup', '2', '--output', str(directory / 'authorization-benchmark.json')])
        stage('Caldwell native Odoo tests', ['bash', 'scripts/test_odoo_module.sh'], native=True)
        vendor_compose = compose(vendor_project, vendor_files)
        database = 'brenner_alltests_' + uuid4().hex[:12]
        try:
            stage('Supplier native Odoo tests (shared addon)', vendor_compose + ['run', '--rm', '--no-deps', 'brenner-odoo', 'odoo',
                  '--database=' + database, '--init=portauth_odoo', '--without-demo=all', '--test-enable',
                  '--test-tags=/portauth_odoo', '--stop-after-init'], native=True)
        finally:
            subprocess.run(vendor_compose + ['exec', '-T', 'brenner-odoo-db', 'dropdb', '-U', 'odoo', '--if-exists', database],
                           check=True, stdout=subprocess.DEVNULL)
        full = 'accept-full-' + run_id
        stage('Live full purchase suite S01-S08', [py, '-m', 'simulation.run', '--suite', 'full', '--run-id', full])
        stage('Independent full-suite audit and Odoo verification', [py, '-m', 'scripts.verify_live_run', '.portauth/simulation/' + full])
        stage('Live agent-first offer acceptance S01 S02 S03 S07', [py, '-m', 'simulation.tests.live_offer_suite',
              '--output', str(directory / ('offers-' + run_id))])
        deny = 'accept-deny-' + run_id
        # The deny fixtures prepare the Odoo payment wizard through raw JSON-2,
        # which isolated role services intentionally do not expose. Run this
        # attack suite with fresh per-role Odoo API keys; the main business and
        # security workflows continue to exercise the isolated agent services.
        direct_env = os.environ.copy()
        direct_env.pop('PORTAUTH_AGENT_SERVICES_REQUIRED', None)
        for role in ('COORDINATOR', 'PROCUREMENT', 'AP', 'PAYMENTS'):
            direct_env.pop('PORTAUTH_AGENT_' + role + '_URL', None)
            direct_env.pop('PORTAUTH_AGENT_' + role + '_TOKEN', None)
        stage('Live deny and ingress fixtures', [py, '-m', 'simulation.tests.live_deny_suite', '--run-id', deny],
              environ=direct_env)
        stage('Independent deny-suite audit and Odoo verification', [py, '-m', 'scripts.verify_live_run', '.portauth/simulation/' + deny])
        stage('Live Brenner RPC bypass and ten-request concurrency', [py, '-m', 'simulation.tests.live_brenner_odoo'])
        stage('Live revocation and issuer-outage acceptance', [py, '-m', 'simulation.tests.live_security_suite',
              '--output', str(directory / 'security')])
    except KeyboardInterrupt:
        failure = 'Interrupted; acceptance did not finish.'
    except (SuiteFailure, subprocess.SubprocessError, OSError, KeyError, ValueError) as exc:
        failure = str(exc) if isinstance(exc, SuiteFailure) else type(exc).__name__ + ': suite setup or execution failed.'
    passed = not failure and len(results) == 13 and all(row['passed'] for row in results)
    (directory / 'summary.json').write_text(json.dumps({'passed': passed, 'failure': failure, 'stages': results}, indent=2) + '\n')
    print('\n' + '=' * 72 + '\nFINAL ACCEPTANCE: ' + ('PASS' if passed else 'FAIL'), flush=True)
    for row in results:
        print(('  PASS ' if row['passed'] else '  FAIL ') + row['name'] + f" ({row['seconds']}s)", flush=True)
    if failure:
        print(failure, flush=True)
    print('Reports: ' + str(directory), flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
