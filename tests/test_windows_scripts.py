"""Contract tests for the Windows launcher, flash, and build PowerShell scripts.

These tests use POSIX mock executables, so they run only where PowerShell 7
(pwsh) is installed on a POSIX host. Windows PowerShell 5.1 syntax is checked
with the PowerShell parser when pwsh is available in CI or on a dev machine.
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
PWSH = os.environ.get('PWSH') or shutil.which('pwsh')

SCRIPTS_TESTABLE = os.name == 'posix' and bool(PWSH)


PODMAN_MOCK = r'''
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
log = os.environ.get('MOCK_PODMAN_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(args) + '\n')

state_file = os.environ.get('MOCK_PODMAN_STATE_FILE', '')


def state():
    if state_file and Path(state_file).exists():
        return Path(state_file).read_text(encoding='utf-8').strip()
    return ''


if args[:1] == ['info']:
    if os.environ.get('MOCK_PODMAN_NOT_READY') == '1' and state() != 'started':
        print('Cannot connect to Podman', file=sys.stderr)
        sys.exit(125)
    print(os.environ.get('MOCK_PODMAN_ROOTLESS', 'true'))
    sys.exit(0)

if args[:2] == ['machine', 'start']:
    if state_file:
        Path(state_file).write_text('started', encoding='utf-8')
    print('machine started')
    sys.exit(int(os.environ.get('MOCK_PODMAN_MACHINE_EXIT', '0')))

if args[:1] == ['pull']:
    print('pulled ' + (args[1] if len(args) > 1 else ''))
    sys.exit(int(os.environ.get('MOCK_PODMAN_PULL_EXIT', '0')))

if args[:1] == ['run']:
    code = int(os.environ.get('MOCK_PODMAN_RUN_EXIT', '0'))
    if code != 0:
        print('bitbake simulated failure', file=sys.stderr)
        sys.exit(code)
    deploy = os.environ.get('MOCK_PODMAN_DEPLOY_DIR')
    if deploy:
        directory = Path(deploy)
        directory.mkdir(parents=True, exist_ok=True)
        for image in ('dev', 'prod'):
            (directory / f'musething-{image}-image-superbird-flashthing.zip').write_bytes(
                b'fake flashthing zip ' + image.encode()
            )
    print('simulated kas build output')
    sys.exit(0)

sys.exit(0)
'''


FLASHTHING_MOCK = r'''
import json
import os
import sys

log = os.environ.get('MOCK_CLI_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(sys.argv[1:]) + '\n')
print('simulated flash done!')
sys.exit(int(os.environ.get('MOCK_CLI_EXIT', '0')))
'''


NODE_MOCK = r'''
import sys
if '--version' in sys.argv:
    print('v18.0.0')
    sys.exit(0)
print('mock node cannot run this script', file=sys.stderr)
sys.exit(1)
'''


HTTP_MOCK_WRAPPER = r'''
function Invoke-RestMethod {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Uri,
        [hashtable]$Headers,
        [switch]$UseBasicParsing,
        [int]$TimeoutSec = 0,
        [Parameter(ValueFromRemainingArguments = $true)]$Rest
    )
    if ($env:MOCK_RELEASE_API_LOG) { Add-Content -LiteralPath $env:MOCK_RELEASE_API_LOG -Value $Uri }
    if ($env:MOCK_RELEASE_API_FAIL -eq '1') { throw 'simulated GitHub API failure' }
    return (Get-Content -LiteralPath $env:MOCK_RELEASE_API_FILE -Raw | ConvertFrom-Json)
}

function Invoke-WebRequest {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Uri,
        [Parameter(Mandatory = $true)][string]$OutFile,
        [hashtable]$Headers,
        [switch]$UseBasicParsing,
        [int]$TimeoutSec = 0,
        [Parameter(ValueFromRemainingArguments = $true)]$Rest
    )
    if ($env:MOCK_RELEASE_LOG) { Add-Content -LiteralPath $env:MOCK_RELEASE_LOG -Value $Uri }
    if ($env:MOCK_RELEASE_DOWNLOAD_FAIL -eq '1') { throw 'simulated download failure' }
    $map = Get-Content -LiteralPath $env:MOCK_RELEASE_ASSET_MAP_FILE -Raw | ConvertFrom-Json
    $property = $map.PSObject.Properties[$Uri]
    if (-not $property) { throw "No mock asset for $Uri" }
    Copy-Item -LiteralPath $property.Value -Destination $OutFile -Force
}

. '__SCRIPT__' @args
'''


GH_MOCK = r'''
import datetime
import hashlib
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
log = os.environ.get('MOCK_GH_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(args) + '\n')


def write_zip(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    data = b'fake release zip ' + name.encode()
    (directory / name).write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (directory / (name + '.sha256')).write_text(f'{digest}  {name}\n', encoding='utf-8')


if args[:2] == ['auth', 'status']:
    print('Logged in to github.com')
    sys.exit(1 if os.environ.get('MOCK_GH_AUTH_FAIL') == '1' else 0)

if args[:2] == ['workflow', 'run']:
    if os.environ.get('MOCK_GH_DISPATCH_FAIL') == '1':
        print('could not find any workflow named dev-image-release.yml', file=sys.stderr)
        sys.exit(1)
    print('Created workflow_dispatch event')
    sys.exit(0)

if args[:2] == ['run', 'list']:
    state_path = os.environ.get('MOCK_GH_RUNLIST_STATE')
    count = 0
    if state_path:
        state_file = Path(state_path)
        if state_file.exists():
            text = state_file.read_text(encoding='utf-8').strip()
            count = int(text) if text else 0
        state_file.write_text(str(count + 1), encoding='utf-8')
    old_run = {
        'databaseId': 1111,
        'status': 'completed',
        'conclusion': 'success',
        'url': 'https://github.com/example/repo/actions/runs/1111',
        'createdAt': '2020-01-01T00:00:00Z',
        'event': 'workflow_dispatch',
        'headBranch': 'old',
    }
    if count == 0:
        print(json.dumps([old_run]))
        sys.exit(0)
    # Keep the new run timestamp old on purpose so tests prove run discovery
    # uses run IDs, not the local clock.
    new_run = {
        'databaseId': 4242,
        'status': 'completed',
        'conclusion': 'success',
        'url': 'https://github.com/example/repo/actions/runs/4242',
        'createdAt': '2020-01-01T00:00:01Z',
        'event': 'workflow_dispatch',
        'headBranch': 'new',
    }
    print(json.dumps([new_run, old_run]))
    sys.exit(0)

if args[:2] == ['run', 'watch']:
    print('watched run')
    sys.exit(int(os.environ.get('MOCK_GH_WATCH_EXIT', '0')))

if args[:2] == ['release', 'download']:
    if '--dir' not in args:
        sys.exit(2)
    directory = Path(args[args.index('--dir') + 1])
    names = [args[index + 1] for index, arg in enumerate(args) if arg == '--pattern']
    names = [name for name in names if name.endswith('.zip')]
    if not names:
        names = ['musething-dev-image-superbird-flashthing.zip']
    for name in names:
        write_zip(directory, name)
    print('downloaded release assets')
    sys.exit(0)

if args[:2] == ['run', 'download']:
    directory = Path(args[args.index('--dir') + 1])
    target = directory / 'release' if os.environ.get('MOCK_GH_ARTIFACT_NESTED') == '1' else directory
    write_zip(target, 'musething-dev-image-superbird-flashthing.zip')
    print('downloaded run artifact')
    sys.exit(0)

if args[:2] == ['repo', 'view']:
    if '--json' in args and 'defaultBranchRef' in args:
        print('main')
    else:
        print('example/repo')
    sys.exit(0)

print('unhandled gh mock command: ' + ' '.join(args), file=sys.stderr)
sys.exit(2)
'''


@unittest.skipUnless(SCRIPTS_TESTABLE, 'PowerShell 7 (pwsh) on a POSIX host is required for Windows script mock tests')
class WindowsScriptTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.temp = Path(self.tempdir.name)
        self.mockbin = self.temp / 'mockbin'
        self.mockbin.mkdir()
        self.home = self.temp / 'home'
        self.home.mkdir()
        self.logs = self.temp / 'logs'
        self.logs.mkdir()
        self.write_mock('podman', PODMAN_MOCK)
        self.write_mock('flashthing-cli', FLASHTHING_MOCK)
        self.write_mock('node', NODE_MOCK)
        self.write_mock('gh', GH_MOCK)

        self.env = os.environ.copy()
        self.env['PATH'] = os.pathsep.join([str(self.mockbin), '/usr/bin', '/bin'])
        self.env['HOME'] = str(self.home)
        self.env['USERPROFILE'] = str(self.home)
        self.env['MOCK_PODMAN_LOG'] = str(self.logs / 'podman.log')
        self.env['MOCK_PODMAN_STATE_FILE'] = str(self.temp / 'podman-state')
        self.env['MOCK_CLI_LOG'] = str(self.logs / 'cli.log')
        self.env['MOCK_GH_LOG'] = str(self.logs / 'gh.log')
        self.env['MOCK_GH_RUNLIST_STATE'] = str(self.temp / 'gh-runlist-state')

    def tearDown(self):
        self.tempdir.cleanup()

    def write_mock(self, name, body):
        path = self.mockbin / name
        path.write_text(f'#!{sys.executable}\n' + textwrap.dedent(body).lstrip(), encoding='utf-8')
        path.chmod(0o755)
        return path

    def read_log(self, name):
        path = self.logs / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

    def make_temp_repo(self):
        repo = self.temp / 'repo'
        (repo / 'scripts').mkdir(parents=True, exist_ok=True)
        (repo / 'kas').mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / 'scripts' / 'build-windows.ps1', repo / 'scripts' / 'build-windows.ps1')
        shutil.copy2(REPO_ROOT / 'scripts' / 'check-flashable-zip.mjs', repo / 'scripts' / 'check-flashable-zip.mjs')
        shutil.copy2(REPO_ROOT / 'kas' / 'musething.yml', repo / 'kas' / 'musething.yml')
        return repo

    def run_script(self, script, arguments, env=None, cwd=None):
        return subprocess.run(
            [PWSH, '-NoProfile', '-File', str(script), *arguments],
            cwd=str(cwd or REPO_ROOT),
            env=env or self.env,
            text=True,
            capture_output=True,
            timeout=90,
        )

    def make_release_fixture(self, mismatch=False):
        assets = Path(tempfile.mkdtemp(prefix='release-assets-', dir=self.temp))
        zip_name = 'musething-dev-image-superbird-flashthing.zip'
        sha_name = zip_name + '.sha256'
        zip_bytes = b'latest dev release zip bytes'
        digest = hashlib.sha256(zip_bytes).hexdigest()
        zip_path = assets / zip_name
        sha_path = assets / sha_name
        zip_path.write_bytes(zip_bytes)
        sha_path.write_text(f'{digest}  {zip_name}\n', encoding='utf-8')
        if mismatch:
            sha_path = assets / 'bad.sha256'
            sha_path.write_text('0' * 64 + f'  {zip_name}\n', encoding='utf-8')

        base = 'https://github.com/example/repo/releases/download'
        old_zip_url = f'{base}/dev-image-older/{zip_name}'
        old_sha_url = f'{base}/dev-image-older/{sha_name}'
        latest_zip_url = f'{base}/dev-image-latest/{zip_name}'
        latest_sha_url = f'{base}/dev-image-latest/{sha_name}'
        draft_zip_url = f'{base}/dev-image-draft/{zip_name}'
        draft_sha_url = f'{base}/dev-image-draft/{sha_name}'
        releases = [
            {
                'tag_name': 'dev-image-older',
                'draft': False,
                'prerelease': True,
                'created_at': '2027-01-01T00:00:00Z',
                'html_url': 'https://github.com/example/repo/releases/tag/dev-image-older',
                'assets': [
                    {'name': zip_name, 'browser_download_url': old_zip_url},
                    {'name': sha_name, 'browser_download_url': old_sha_url},
                ],
            },
            {
                'tag_name': 'dev-image-latest',
                'draft': False,
                'prerelease': True,
                'created_at': '2027-01-02T00:00:00Z',
                'html_url': 'https://github.com/example/repo/releases/tag/dev-image-latest',
                'assets': [
                    {'name': zip_name, 'browser_download_url': latest_zip_url},
                    {'name': sha_name, 'browser_download_url': latest_sha_url},
                ],
            },
            {
                'tag_name': 'dev-image-draft',
                'draft': True,
                'prerelease': True,
                'created_at': '2027-03-01T00:00:00Z',
                'html_url': 'https://github.com/example/repo/releases/tag/dev-image-draft',
                'assets': [
                    {'name': zip_name, 'browser_download_url': draft_zip_url},
                    {'name': sha_name, 'browser_download_url': draft_sha_url},
                ],
            },
            {
                'tag_name': 'dev-image-no-assets',
                'draft': False,
                'prerelease': True,
                'created_at': '2027-02-01T00:00:00Z',
                'html_url': 'https://github.com/example/repo/releases/tag/dev-image-no-assets',
                'assets': [],
            },
        ]
        api_file = assets / 'releases.json'
        api_file.write_text(json.dumps(releases), encoding='utf-8')
        asset_map = {latest_zip_url: str(zip_path), latest_sha_url: str(sha_path)}
        asset_map_file = assets / 'asset-map.json'
        asset_map_file.write_text(json.dumps(asset_map), encoding='utf-8')
        return {
            'zip_name': zip_name,
            'sha_name': sha_name,
            'zip_bytes': zip_bytes,
            'digest': digest,
            'api_file': api_file,
            'asset_map_file': asset_map_file,
            'latest_zip_url': latest_zip_url,
            'latest_sha_url': latest_sha_url,
        }

    def release_env(self, fixture, base_env=None):
        env = (base_env or self.env).copy()
        env['MOCK_RELEASE_API_FILE'] = str(fixture['api_file'])
        env['MOCK_RELEASE_ASSET_MAP_FILE'] = str(fixture['asset_map_file'])
        env['MOCK_RELEASE_API_LOG'] = str(self.logs / 'release-api.log')
        env['MOCK_RELEASE_LOG'] = str(self.logs / 'release-download.log')
        return env

    def run_script_with_http_mock(self, script, arguments, env=None, cwd=None):
        wrapper = self.temp / 'http-mock-wrapper.ps1'
        safe_script = str(script).replace("'", "''")
        wrapper.write_text(HTTP_MOCK_WRAPPER.replace('__SCRIPT__', safe_script), encoding='utf-8')
        return subprocess.run(
            [PWSH, '-NoProfile', '-File', str(wrapper), *arguments],
            cwd=str(cwd or REPO_ROOT),
            env=env or self.env,
            text=True,
            capture_output=True,
            timeout=90,
        )

    def test_powershell_scripts_parse(self):
        for name in ('start-flasher.ps1', 'flash-windows.ps1', 'build-windows.ps1', 'setup-podman-runner.ps1', 'test-browser-flasher.ps1'):
            path = REPO_ROOT / 'scripts' / name
            result = subprocess.run(
                [PWSH, '-NoProfile', '-Command',
                 '$tokens=$null; $errors=$null; '
                 f'[System.Management.Automation.Language.Parser]::ParseFile("{path}", [ref]$tokens, [ref]$errors) | Out-Null; '
                 'if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }'],
                env=self.env, text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, f'{name}: {result.stdout}\n{result.stderr}')

    def test_start_flasher_builtin_server(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]

        args = [PWSH, '-NoProfile', '-File', str(REPO_ROOT / 'scripts' / 'start-flasher.ps1'),
                '-Port', str(port), '-Server', 'powershell', '-NoOpen']
        proc = subprocess.Popen(
            args, cwd=str(REPO_ROOT), env=self.env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            deadline = time.time() + 25
            while time.time() < deadline:
                if proc.poll() is not None:
                    self.fail(f'start-flasher exited early ({proc.returncode}): {proc.stdout.read()}')
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/flasher/', timeout=1) as response:
                        if response.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                self.fail('start-flasher did not start within 25 seconds')

            def request(method, path):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                conn.request(method, path)
                response = conn.getresponse()
                body = response.read()
                headers = {key.lower(): value for key, value in response.getheaders()}
                conn.close()
                return response.status, headers, body

            status, headers, _ = request('GET', '/')
            self.assertEqual(status, 302)
            self.assertEqual(headers.get('location'), '/flasher/')

            status, headers, body = request('GET', '/flasher/')
            self.assertEqual(status, 200)
            self.assertEqual(headers.get('content-type'), 'text/html; charset=utf-8')
            self.assertIn(b'Muse Thing Web Flasher', body)

            status, headers, body = request('GET', '/flasher/flasher.js')
            self.assertEqual(status, 200)
            self.assertIn('text/javascript', headers.get('content-type', ''))

            status, headers, body = request('HEAD', '/flasher/vendor/flashthing/flashthing_wasm_bg.wasm')
            self.assertEqual(status, 200)
            self.assertEqual(headers.get('content-type'), 'application/wasm')
            self.assertGreater(int(headers.get('content-length', '0')), 1_000_000)
            self.assertEqual(body, b'')

            status, _, _ = request('GET', '/flasher/missing.js')
            self.assertEqual(status, 404)

            status, headers, _ = request('POST', '/flasher/')
            self.assertEqual(status, 405)
            self.assertEqual(headers.get('allow'), 'GET, HEAD')

            status, _, body = request('GET', '/flasher/%2e%2e%2f%2e%2e%2fpackage.json')
            self.assertIn(status, (400, 404))
            self.assertNotIn(b'"name": "muse-thing"', body)

            second = self.run_script(
                REPO_ROOT / 'scripts' / 'start-flasher.ps1',
                ['-Port', str(port), '-Server', 'powershell', '-NoOpen'],
            )
            self.assertNotEqual(second.returncode, 0)
            self.assertIn('already in use', second.stdout + second.stderr)
        finally:
            proc.terminate()
            try:
                output, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, 9)
                output, _ = proc.communicate()
        self.assertIn(f'http://localhost:{port}/flasher/', output)
        self.assertIn('Press Ctrl+C to stop', output)

    def test_start_flasher_builtin_server_blocks_symlink_escape(self):
        repo = self.temp / 'flasher-repo'
        (repo / 'scripts').mkdir(parents=True)
        (repo / 'docs' / 'flasher').mkdir(parents=True)
        (repo / 'docs' / 'nested').mkdir(parents=True)
        outside = self.temp / 'outside'
        outside.mkdir()
        (outside / 'secret.txt').write_text('do not serve\n', encoding='utf-8')
        (outside / 'index.html').write_text('outside index\n', encoding='utf-8')
        shutil.copy2(REPO_ROOT / 'scripts' / 'start-flasher.ps1', repo / 'scripts' / 'start-flasher.ps1')
        shutil.copy2(REPO_ROOT / 'scripts' / 'serve-flasher.mjs', repo / 'scripts' / 'serve-flasher.mjs')
        (repo / 'docs' / 'flasher' / 'index.html').write_text('<!doctype html><title>inside</title>\n', encoding='utf-8')
        os.symlink(outside, repo / 'docs' / 'escape')
        os.symlink(outside, repo / 'docs' / 'linkdir')

        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        args = [PWSH, '-NoProfile', '-File', str(repo / 'scripts' / 'start-flasher.ps1'),
                '-Port', str(port), '-Server', 'powershell', '-NoOpen']
        proc = subprocess.Popen(
            args, cwd=str(repo), env=self.env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            deadline = time.time() + 25
            while time.time() < deadline:
                if proc.poll() is not None:
                    self.fail(f'start-flasher exited early ({proc.returncode}): {proc.stdout.read()}')
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/flasher/', timeout=1) as response:
                        if response.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                self.fail('start-flasher did not start within 25 seconds')

            for path in ('/escape/secret.txt', '/escape/', '/linkdir/', '/linkdir/index.html'):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                conn.request('GET', path)
                response = conn.getresponse()
                body = response.read()
                conn.close()
                self.assertEqual(response.status, 404, path)
                self.assertNotIn(b'do not serve', body)
                self.assertNotIn(b'outside index', body)
        finally:
            proc.terminate()
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, 9)
                proc.communicate()

    def test_flash_windows_dry_run_and_cli_flash(self):
        zip_path = self.temp / 'musething-dev-image-superbird-flashthing.zip'
        zip_path.write_bytes(b'fake flashthing zip for tests')
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        (self.temp / (zip_path.name + '.sha256')).write_text(f'{digest}  {zip_path.name}\n', encoding='utf-8')

        dry = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-ZipPath', str(zip_path), '-DryRun', '-NoDeviceCheck', '-SkipZipCheck'],
        )
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertIn('Dry run: no flash was started.', dry.stdout)
        self.assertIn(digest, dry.stdout)
        self.assertIn('SHA-256 matches', dry.stdout)
        self.assertIn('Flash command:', dry.stdout)
        self.assertEqual(self.read_log('cli.log'), [])

        flashed = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-ZipPath', str(zip_path), '-NoDeviceCheck', '-SkipZipCheck', '-WaitSeconds', '0'],
        )
        self.assertEqual(flashed.returncode, 0, flashed.stdout + flashed.stderr)
        self.assertIn('simulated flash done!', flashed.stdout)
        self.assertIn('flashthing-cli finished', flashed.stdout)
        calls = self.read_log('cli.log')
        self.assertEqual(calls, [[str(zip_path.resolve())]])

        failing_env = self.env.copy()
        failing_env['MOCK_CLI_EXIT'] = '7'
        failed = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-ZipPath', str(zip_path), '-NoDeviceCheck', '-SkipZipCheck'],
            env=failing_env,
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('flashthing-cli failed with exit code 7', failed.stdout + failed.stderr)

    def test_flash_windows_checksum_and_missing_file_errors(self):
        zip_path = self.temp / 'image.zip'
        zip_path.write_bytes(b'fake flashthing zip')
        (self.temp / 'image.zip.sha256').write_text('0' * 64 + '  image.zip\n', encoding='utf-8')
        mismatch = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-ZipPath', str(zip_path), '-DryRun', '-NoDeviceCheck', '-SkipZipCheck'],
        )
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn('does not match', mismatch.stdout + mismatch.stderr)
        self.assertEqual(self.read_log('cli.log'), [])

        missing = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-ZipPath', str(self.temp / 'nope.zip'), '-DryRun', '-NoDeviceCheck'],
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('Image ZIP not found', missing.stdout + missing.stderr)

    def test_flash_windows_auto_detects_downloads_zip(self):
        downloads = self.home / 'Downloads'
        downloads.mkdir()
        zip_path = downloads / 'musething-dev-image-superbird-flashthing.zip'
        zip_path.write_bytes(b'downloaded fake zip')
        result = self.run_script(
            REPO_ROOT / 'scripts' / 'flash-windows.ps1',
            ['-DryRun', '-NoDeviceCheck', '-SkipZipCheck'],
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Using newest image ZIP', result.stdout)
        self.assertIn(str(zip_path), result.stdout)

    def test_build_windows_podman_dry_run(self):
        repo = self.make_temp_repo()
        result = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'podman', '-DryRun', '-SkipDiskCheck'],
            cwd=repo,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('podman pull ghcr.io/siemens/kas/kas:5.5', result.stdout)
        self.assertIn('podman run --rm --init --user=root', result.stdout)
        self.assertNotIn('--userns=keep-id', result.stdout)
        self.assertIn(f'{repo.resolve()}:/repo:rw', result.stdout)
        self.assertIn('--target musething-dev-image kas/musething.yml', result.stdout)
        self.assertIn('Dry run: no image was pulled and no build was started.', result.stdout)
        calls = self.read_log('podman.log')
        self.assertEqual(calls, [['info']], calls)

        all_images = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'podman', '-DryRun', '-SkipDiskCheck', '-ReleaseSet', 'all'],
            cwd=repo,
        )
        self.assertEqual(all_images.returncode, 0, all_images.stdout + all_images.stderr)
        self.assertNotIn('--userns=keep-id', all_images.stdout)
        self.assertNotIn('--target', all_images.stdout)
        self.assertIn('kas/musething.yml', all_images.stdout)

    def test_build_windows_podman_build_and_download_outputs(self):
        repo = self.make_temp_repo()
        deploy = repo / 'build' / 'tmp' / 'deploy' / 'images' / 'superbird'
        env = self.env.copy()
        env['MOCK_PODMAN_NOT_READY'] = '1'
        env['MOCK_PODMAN_DEPLOY_DIR'] = str(deploy)
        result = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'podman', '-SkipDiskCheck'],
            env=env, cwd=repo,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Trying to start the Podman machine', result.stdout)
        self.assertIn('Built ZIP:', result.stdout)
        self.assertIn('start-flasher.ps1 -ZipPath', result.stdout)
        zip_path = deploy / 'musething-dev-image-superbird-flashthing.zip'
        self.assertTrue(zip_path.is_file())
        expected_hash = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        self.assertEqual((deploy / (zip_path.name + '.sha256')).read_text(encoding='utf-8').split()[0], expected_hash)
        calls = self.read_log('podman.log')
        commands = [call[0] for call in calls]
        self.assertEqual(commands, ['info', 'machine', 'info', 'pull', 'run'], calls)
        run_args = calls[-1]
        self.assertNotIn('--userns=keep-id', run_args)
        self.assertIn('--user=root', run_args)
        self.assertIn('--target', run_args)
        self.assertIn('musething-dev-image', run_args)
        self.assertEqual(run_args[-1], 'kas/musething.yml')
        self.assertIn(f'{repo.resolve()}:/work:rw', run_args)

    def test_build_windows_podman_failure_and_missing_podman(self):
        repo = self.make_temp_repo()
        failing_env = self.env.copy()
        failing_env['MOCK_PODMAN_RUN_EXIT'] = '7'
        failed = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'podman', '-SkipDiskCheck'],
            env=failing_env, cwd=repo,
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('Podman kas build failed with exit code 7', failed.stdout + failed.stderr)

        no_podman_env = self.env.copy()
        no_podman_bin = self.temp / 'no-podman-bin'
        no_podman_bin.mkdir()
        no_podman_env['PATH'] = str(no_podman_bin)
        missing = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'podman', '-SkipDiskCheck'],
            env=no_podman_env, cwd=repo,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('Podman was not found', missing.stdout + missing.stderr)

    def test_build_windows_github_dispatch_wait_and_download(self):
        repo = self.make_temp_repo()
        downloads = self.temp / 'downloads'
        result = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'github', '-Repo', 'example/repo', '-Ref', 'test-branch',
             '-Tag', 'dev-image-test', '-DownloadDir', str(downloads), '-NoOpen'],
            cwd=repo,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Workflow dispatched.', result.stdout)
        self.assertIn('Run ID: 4242', result.stdout)
        self.assertIn('Downloaded ZIP:', result.stdout)
        zip_path = downloads / 'musething-dev-image-superbird-flashthing.zip'
        self.assertTrue(zip_path.is_file())
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        self.assertIn(digest, result.stdout)

        calls = self.read_log('gh.log')
        self.assertEqual(calls[0], ['auth', 'status'])
        dispatch = next(call for call in calls if call[:2] == ['workflow', 'run'])
        self.assertEqual(dispatch[:6], ['workflow', 'run', 'dev-image-release.yml', '--repo', 'example/repo', '--ref'])
        self.assertIn('test-branch', dispatch)
        for expected in (
            'tag=dev-image-test', 'prerelease=true', 'release_set=dev',
            'dry_run=false', 'clean_build=false', 'hardware_verified=false',
        ):
            self.assertIn(expected, dispatch)
        run_lists = [call for call in calls if call[:2] == ['run', 'list']]
        self.assertGreaterEqual(len(run_lists), 2)
        self.assertTrue(all('--branch' not in call for call in run_lists))
        self.assertIn(['run', 'watch', '4242', '--repo', 'example/repo', '--exit-status'], calls)
        release_download = [call for call in calls if call[:2] == ['release', 'download']]
        self.assertEqual(len(release_download), 1)
        self.assertIn('musething-dev-image-superbird-flashthing.zip', release_download[0])
        self.assertIn('musething-dev-image-superbird-flashthing.zip.sha256', release_download[0])
        self.assertIn('--clobber', release_download[0])

    def test_build_windows_github_dry_run_uses_artifact(self):
        repo = self.make_temp_repo()
        downloads = self.temp / 'artifact-download'
        env = self.env.copy()
        env['MOCK_GH_ARTIFACT_NESTED'] = '1'
        result = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'github', '-Repo', 'example/repo', '-Ref', 'main',
             '-Tag', 'dev-image-dry', '-DryRun', '-DownloadDir', str(downloads), '-NoOpen'],
            env=env, cwd=repo,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Downloaded ZIP:', result.stdout)
        zip_path = downloads / 'release' / 'musething-dev-image-superbird-flashthing.zip'
        self.assertTrue(zip_path.is_file(), result.stdout)
        calls = self.read_log('gh.log')
        dispatch = next(call for call in calls if call[:2] == ['workflow', 'run'])
        self.assertIn('dry_run=true', dispatch)
        self.assertTrue(any(call[:2] == ['run', 'download'] and 'release-files' in call for call in calls))
        self.assertFalse(any(call[:2] == ['release', 'download'] for call in calls))

    def test_build_windows_github_watch_and_dispatch_failures(self):
        repo = self.make_temp_repo()
        base_args = ['-Method', 'github', '-Repo', 'example/repo', '-Ref', 'main',
                     '-Tag', 'dev-image-test', '-DownloadDir', str(self.temp / 'dl'), '-NoOpen']

        watch_env = self.env.copy()
        watch_env['MOCK_GH_WATCH_EXIT'] = '1'
        watch_failed = self.run_script(repo / 'scripts' / 'build-windows.ps1', base_args, env=watch_env, cwd=repo)
        self.assertNotEqual(watch_failed.returncode, 0)
        self.assertIn('did not succeed', watch_failed.stdout + watch_failed.stderr)
        self.assertIn('--log-failed', watch_failed.stdout + watch_failed.stderr)

        dispatch_env = self.env.copy()
        dispatch_env['MOCK_GH_DISPATCH_FAIL'] = '1'
        dispatch_failed = self.run_script(repo / 'scripts' / 'build-windows.ps1', base_args, env=dispatch_env, cwd=repo)
        self.assertNotEqual(dispatch_failed.returncode, 0)
        self.assertIn('could not start the workflow', dispatch_failed.stdout + dispatch_failed.stderr)

    def test_build_windows_release_fallback_downloads_latest_dev(self):
        repo = self.make_temp_repo()
        fixture = self.make_release_fixture()
        args_base = ['-Method', 'github', '-Repo', 'example/repo', '-Ref', 'main',
                     '-Tag', 'dev-image-test', '-NoOpen']

        # gh installed but not logged in: replace stale files with the latest release.
        auth_downloads = self.temp / 'fallback-auth-downloads'
        auth_downloads.mkdir()
        (auth_downloads / fixture['zip_name']).write_bytes(b'stale zip')
        (auth_downloads / fixture['sha_name']).write_text('stale checksum\n', encoding='utf-8')
        auth_env = self.env.copy()
        auth_env['MOCK_GH_AUTH_FAIL'] = '1'
        env = self.release_env(fixture, auth_env)
        result = self.run_script_with_http_mock(
            repo / 'scripts' / 'build-windows.ps1',
            [*args_base, '-DownloadDir', str(auth_downloads)],
            env=env, cwd=repo,
        )
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertIn('GitHub CLI is not logged in. Trying GitHub Releases directly instead.', out)
        self.assertIn('Latest dev release: dev-image-latest', out)
        self.assertIn('Downloaded the latest dev image from GitHub Releases:', out)
        self.assertIn('dev-image-latest', out)
        self.assertIn(fixture['digest'], out)
        self.assertIn('The ZIP SHA-256 matches the downloaded .sha256 file.', out)
        self.assertNotIn('Start the build in GitHub Actions', out)
        self.assertEqual((auth_downloads / fixture['zip_name']).read_bytes(), fixture['zip_bytes'])
        checksum_text = (auth_downloads / fixture['sha_name']).read_text(encoding='utf-8')
        self.assertIn(fixture['digest'], checksum_text)
        self.assertFalse(any(path.name.endswith('.part') for path in auth_downloads.iterdir()))
        api_log = (self.logs / 'release-api.log').read_text(encoding='utf-8')
        self.assertIn('https://api.github.com/repos/example/repo/releases?per_page=100', api_log)
        download_log = (self.logs / 'release-download.log').read_text(encoding='utf-8').splitlines()
        self.assertEqual(download_log, [fixture['latest_sha_url'], fixture['latest_zip_url']])
        self.assertEqual(self.read_log('gh.log'), [['auth', 'status']])

        # gh not installed at all: download still runs without gh.
        for log_name in ('gh.log', 'release-api.log', 'release-download.log'):
            log_path = self.logs / log_name
            if log_path.exists():
                log_path.unlink()
        missing_downloads = self.temp / 'fallback-no-gh-downloads'
        missing_env = self.env.copy()
        empty_path = self.temp / 'empty-fallback-path'
        empty_path.mkdir()
        missing_env['PATH'] = str(empty_path)
        env2 = self.release_env(fixture, missing_env)
        result2 = self.run_script_with_http_mock(
            repo / 'scripts' / 'build-windows.ps1',
            [*args_base, '-DownloadDir', str(missing_downloads)],
            env=env2, cwd=repo,
        )
        out2 = result2.stdout + result2.stderr
        self.assertEqual(result2.returncode, 0, out2)
        self.assertIn('GitHub CLI (gh) was not found. Trying GitHub Releases directly instead.', out2)
        self.assertIn('Downloaded the latest dev image from GitHub Releases:', out2)
        self.assertIn(fixture['digest'], out2)
        self.assertEqual((missing_downloads / fixture['zip_name']).read_bytes(), fixture['zip_bytes'])
        self.assertIn(fixture['digest'], (missing_downloads / fixture['sha_name']).read_text(encoding='utf-8'))
        self.assertFalse((self.logs / 'gh.log').exists())

    def test_build_windows_release_fallback_failures_show_workflow_page(self):
        repo = self.make_temp_repo()
        args_base = ['-Method', 'github', '-Repo', 'example/repo', '-Ref', 'main',
                     '-Tag', 'dev-image-test', '-NoOpen']

        api_fixture = self.make_release_fixture()
        api_env = self.env.copy()
        api_env['MOCK_GH_AUTH_FAIL'] = '1'
        api_env['MOCK_RELEASE_API_FAIL'] = '1'
        api_env = self.release_env(api_fixture, api_env)
        api_failed = self.run_script_with_http_mock(
            repo / 'scripts' / 'build-windows.ps1',
            [*args_base, '-DownloadDir', str(self.temp / 'dl-api')],
            env=api_env, cwd=repo,
        )
        api_out = api_failed.stdout + api_failed.stderr
        self.assertEqual(api_failed.returncode, 0, api_out)
        self.assertIn('Could not download the latest dev image', api_out)
        self.assertIn('GitHub Releases API request failed', api_out)
        self.assertIn('https://github.com/example/repo/actions/workflows/dev-image-release.yml', api_out)
        self.assertIn('tag: dev-image-test', api_out)
        self.assertIn('release_set: dev', api_out)
        self.assertIn('Select branch/ref: main', api_out)
        self.assertFalse((self.logs / 'release-download.log').exists())

        mismatch_fixture = self.make_release_fixture(mismatch=True)
        mismatch_downloads = self.temp / 'fallback-mismatch-downloads'
        mismatch_env = self.env.copy()
        mismatch_env['MOCK_GH_AUTH_FAIL'] = '1'
        mismatch_env = self.release_env(mismatch_fixture, mismatch_env)
        mismatch = self.run_script_with_http_mock(
            repo / 'scripts' / 'build-windows.ps1',
            [*args_base, '-DownloadDir', str(mismatch_downloads)],
            env=mismatch_env, cwd=repo,
        )
        mismatch_out = mismatch.stdout + mismatch.stderr
        self.assertEqual(mismatch.returncode, 0, mismatch_out)
        self.assertIn('Could not download the latest dev image', mismatch_out)
        self.assertIn('does not match the downloaded .sha256 file', mismatch_out)
        self.assertIn('https://github.com/example/repo/actions/workflows/dev-image-release.yml', mismatch_out)
        self.assertFalse((mismatch_downloads / mismatch_fixture['zip_name']).exists())
        self.assertFalse((mismatch_downloads / mismatch_fixture['sha_name']).exists())
        if mismatch_downloads.exists():
            self.assertFalse(any(path.name.endswith('.part') for path in mismatch_downloads.iterdir()))

    def test_build_windows_auto_prefers_podman_and_validates_hardware_flag(self):
        repo = self.make_temp_repo()
        auto = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'auto', '-DryRun', '-SkipDiskCheck'],
            cwd=repo,
        )
        self.assertEqual(auto.returncode, 0, auto.stdout + auto.stderr)
        self.assertIn('Method: podman', auto.stdout)

        hardware = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'github', '-Repo', 'example/repo', '-HardwareVerified', '-NoOpen'],
            cwd=repo,
        )
        self.assertNotEqual(hardware.returncode, 0)
        self.assertIn('HardwareVerified needs -HardwareEvidenceUrl', hardware.stdout + hardware.stderr)

        bad_url = self.run_script(
            repo / 'scripts' / 'build-windows.ps1',
            ['-Method', 'github', '-Repo', 'example/repo', '-HardwareEvidenceUrl', 'http://example.com', '-NoOpen'],
            cwd=repo,
        )
        self.assertNotEqual(bad_url.returncode, 0)
        self.assertIn('must use https://', bad_url.stdout + bad_url.stderr)

    def test_browser_flasher_script_validates_inputs(self):
        script = REPO_ROOT / 'scripts' / 'test-browser-flasher.ps1'
        zip_path = self.temp / 'image.zip'
        zip_path.write_bytes(b'PK\x05\x06' + b'\0' * 18)
        token_path = self.temp / 'bad-token.txt'
        token_path.write_text('not a token\n', encoding='utf-8')
        manifest_path = self.temp / 'manifest.json'
        manifest_path.write_text(json.dumps({
            'schema': 1,
            'image': 'dev',
            'name': 'Muse Thing dev image',
            'version': '1.0',
            'description': 'Test image',
            'tag': 'dev-image-test',
            'commit': 'a' * 40,
            'asset': 'musething-dev-image-superbird-flashthing.zip',
            'assetUrl': 'https://github.com/example/repo/releases/download/dev-image-test/musething-dev-image-superbird-flashthing.zip',
            'releaseUrl': 'https://github.com/example/repo/releases/tag/dev-image-test',
            'size': 1234,
            'sha256': 'b' * 64,
            'builtAt': '2027-01-15T00:00:00Z',
            'workflowRunUrl': 'https://github.com/example/repo/actions/runs/1',
            'hardwareVerified': False,
            'hardwareEvidenceUrl': None,
        }), encoding='utf-8')

        missing = self.run_script(script, [
            '-ZipPath', str(self.temp / 'missing.zip'),
            '-LatestManifest', str(manifest_path),
            '-TokenFile', str(token_path),
            '-NoDownload',
        ])
        self.assertNotEqual(missing.returncode, 0)
        out = missing.stdout + missing.stderr
        self.assertIn('Image ZIP not found', out)

        bad_token = self.run_script(script, [
            '-ZipPath', str(zip_path),
            '-LatestManifest', str(manifest_path),
            '-TokenFile', str(token_path),
            '-NoDownload',
        ])
        self.assertNotEqual(bad_token.returncode, 0)
        out = bad_token.stdout + bad_token.stderr
        self.assertIn('does not contain a valid Muse SDK token', out)
        self.assertNotIn('not a token', out)

        no_zip_repo = self.temp / 'no-zip-repo'
        (no_zip_repo / 'scripts').mkdir(parents=True)
        shutil.copy2(script, no_zip_repo / 'scripts' / script.name)
        isolated_temp = self.temp / 'empty-temp'
        isolated_temp.mkdir()
        env = self.env.copy()
        env['TEMP'] = str(isolated_temp)
        env['TMP'] = str(isolated_temp)
        no_zip = self.run_script(
            no_zip_repo / 'scripts' / script.name,
            ['-LatestManifest', str(manifest_path), '-TokenFile', str(token_path), '-NoDownload'],
            env=env,
            cwd=no_zip_repo,
        )
        self.assertNotEqual(no_zip.returncode, 0)
        self.assertIn('No local dev image ZIP was found', no_zip.stdout + no_zip.stderr)


if __name__ == '__main__':
    unittest.main()
