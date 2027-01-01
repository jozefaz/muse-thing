# Release workflow regression checks. Requires PyYAML and node.
# Usage: python3 scripts/test-release-workflow.py
import json, os, pathlib, shutil, struct, subprocess, sys, tempfile, zipfile, yaml
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WF = yaml.safe_load((ROOT/'.github/workflows/dev-image-release.yml').read_text())
PAGES = yaml.safe_load((ROOT/'.github/workflows/pages.yml').read_text())
CI = yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text())

def make_synthetic_zip(path, with_env=True):
    wic = bytearray(1024 + 128)
    wic[512:520] = b'EFI PART'
    struct.pack_into('<I', wic, 512 + 12, 92)
    struct.pack_into('<Q', wic, 512 + 40, 34)
    struct.pack_into('<Q', wic, 512 + 48, 100000)
    struct.pack_into('<Q', wic, 512 + 72, 2)
    struct.pack_into('<I', wic, 512 + 80, 1)
    struct.pack_into('<I', wic, 512 + 84, 128)
    if with_env:
        off = 1024
        wic[off] = 1
        struct.pack_into('<Q', wic, off + 32, 4096)
        struct.pack_into('<Q', wic, off + 40, 20479)
        name = 'env'.encode('utf-16le')
        wic[off + 56:off + 56 + len(name)] = name
    meta = {
        'name': 'Muse Thing test image',
        'version': '1.0',
        'description': 'Synthetic test',
        'metadataVersion': 2,
        'steps': [{'type': 'writeUserArea', 'value': {'lba': 0, 'data': {'filePath': './superbird.wic'}}}],
    }
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('meta.json', json.dumps(meta))
        archive.writestr('superbird.wic', bytes(wic))

FIXTURES = pathlib.Path(tempfile.mkdtemp(prefix='wffix-'))
OK_ZIP = FIXTURES / 'ok.zip'
NO_ENV_ZIP = FIXTURES / 'no-env.zip'
make_synthetic_zip(OK_ZIP)
make_synthetic_zip(NO_ENV_ZIP, with_env=False)

def get_step(doc, job, name):
    for step in doc['jobs'][job]['steps']:
        if step.get('name') == name:
            return step
    raise KeyError(name)

def script(doc, job, name):
    return get_step(doc, job, name)['run']

STUB_BIN = pathlib.Path(tempfile.mkdtemp(prefix='wfbin-'))
(STUB_BIN / 'gh').write_text('''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "${STUB_LOG:?}"
case "$1" in
  api)
    endpoint="$2"
    case "$endpoint" in
      *"/git/ref/tags/"*)
        mode="${STUB_TAG_MODE:-missing}"
        if [ "$mode" = "missing" ]; then echo 'gh: Not Found (HTTP 404)' >&2; exit 1; fi
        if [ "$mode" = "error" ]; then echo 'gh: Internal Server Error (HTTP 502)' >&2; exit 1; fi
        if [ "$mode" = "same" ]; then printf 'commit %s\\n' "${STUB_SHA:-$GITHUB_SHA}"; exit 0; fi
        if [ "$mode" = "mismatch" ]; then printf 'commit 0000000000000000000000000000000000000000\\n'; exit 0; fi
        if [ "$mode" = "annotated-same" ]; then printf 'tag tagobj\\n'; exit 0; fi
        ;;
      *"/git/tags/tagobj")
        printf '%s\\n' "${STUB_SHA:-$GITHUB_SHA}"; exit 0 ;;
      *"/compare/"*)
        if [ "${STUB_COMPARE_FAIL:-0}" = "1" ]; then exit 1; fi
        cat "${STUB_COMPARE_FILE:?}"; exit 0 ;;
      *"/releases?per_page="*)
        printf '%s\\n' "${STUB_PAGES_TAG:-}"; exit 0 ;;
    esac
    exit 1 ;;
  release)
    case "$2" in
      view)
        if [ "${STUB_RELEASE_VIEW_EXIT:-1}" = "0" ]; then
          echo "${STUB_RELEASE_ASSETS:-}"
          exit 0
        fi
        exit 1 ;;
      list) printf '%s\\n' "${STUB_PREVIOUS_TAG:-}"; exit 0 ;;
      create|upload|edit|delete-asset) exit 0 ;;
      download)
        out=""; prev=""
        for arg in "$@"; do
          if [ "$prev" = "--output" ]; then out="$arg"; fi
          prev="$arg"
        done
        if [ -n "$out" ]; then printf '{"schema":1}\\n' > "$out"; fi
        exit 0 ;;
    esac
    exit 1 ;;
esac
exit 1
''')
os.chmod(STUB_BIN / 'gh', 0o755)
(STUB_BIN / 'docker').write_text('#!/usr/bin/env bash\nexit 0\n')
os.chmod(STUB_BIN / 'docker', 0o755)

BASE_ENV = {
    'PATH': f"{STUB_BIN}:{os.environ['PATH']}",
    'HOME': tempfile.gettempdir(),
    'GITHUB_SERVER_URL': 'https://github.com',
    'GITHUB_REPOSITORY': 'example/muse-thing',
    'GITHUB_REPOSITORY_OWNER': 'example',
    'GITHUB_SHA': 'a' * 40,
    'GITHUB_REF': 'refs/heads/main',
    'GITHUB_RUN_ID': '42',
    'GITHUB_RUN_NUMBER': '7',
    'STUB_LOG': '/tmp/wf-stub.log',
    'STUB_SHA': 'a' * 40,
}

def run_script(text, cwd, env=None, expect=0, label=''):
    merged = dict(BASE_ENV)
    merged.update(env or {})
    result = subprocess.run(['bash', '-c', text], cwd=cwd, env=merged, text=True, capture_output=True)
    if result.returncode != expect:
        print('FAIL', label, 'rc=', result.returncode, 'expected', expect)
        print('STDOUT:', result.stdout[-2000:])
        print('STDERR:', result.stderr[-2000:])
        sys.exit(1)
    return result

def check_script(cond, label):
    if not cond:
        print('FAIL', label)
        sys.exit(1)

def reset_log():
    pathlib.Path(BASE_ENV['STUB_LOG']).write_text('')

def stub_log():
    return pathlib.Path(BASE_ENV['STUB_LOG']).read_text()

# 1. Input validation
check = script(WF, 'build', 'Check release inputs')
base = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'RELEASE_TAG': 'dev-image-2027-01-15', 'RELEASE_SET': 'dev', 'TAG_INPUT': 'dev-image-2027-01-15', 'VERIFIED_INPUT': 'false', 'EVIDENCE_URL_INPUT': ''}
run_script(check, ROOT, base, 0, 'inputs ok')
run_script(check, ROOT, {**base, 'TAG_INPUT': ''}, 1, 'inputs empty tag')
run_script(check, ROOT, {**base, 'RELEASE_TAG': 'bad tag'}, 1, 'inputs bad tag')
run_script(check, ROOT, {**base, 'RELEASE_SET': 'other'}, 1, 'inputs bad set')
run_script(check, ROOT, {**base, 'VERIFIED_INPUT': 'true', 'EVIDENCE_URL_INPUT': ''}, 1, 'inputs verified no url')
run_script(check, ROOT, {**base, 'VERIFIED_INPUT': 'true', 'EVIDENCE_URL_INPUT': 'http://example.com/x'}, 1, 'inputs verified http')
run_script(check, ROOT, {**base, 'VERIFIED_INPUT': 'true', 'EVIDENCE_URL_INPUT': 'https://example.com/x'}, 0, 'inputs verified https')

# 2. Build identity
tmp = pathlib.Path(tempfile.mkdtemp(prefix='wfid-'))
run_script(script(WF, 'build', 'Write build identity'), tmp, {'RELEASE_TAG': 'prod-image-2027-01-15', 'RELEASE_SET': 'all', 'GITHUB_SHA': 'b' * 40, 'GITHUB_REF': 'refs/tags/prod-image-2027-01-15'}, 0, 'build identity')
data = json.loads((tmp / 'build-release-info.json').read_text())
check_script(data['tag'] == 'prod-image-2027-01-15' and data['commit'] == 'b' * 40 and data['release_set'] == 'all', 'build identity fields')
check_script(data['workflow_run_url'] == 'https://github.com/example/muse-thing/actions/runs/42', 'build identity run url')
from musething.system_info import read_build_info
info = read_build_info(tmp / 'build-release-info.json')
check_script(info['tag'] == data['tag'] and info['built_at'] == data['built_at'], 'build identity read_build_info')

# 3. Disk guard
disk = script(WF, 'build', 'Check free disk space')
run_script(disk, ROOT, {'MIN_FREE_DISK_GIB': '999999'}, 1, 'disk low fails')
run_script(disk, ROOT, {'MIN_FREE_DISK_GIB': '1'}, 0, 'disk ok')

# 3b. Clear old release output and build tool check
clear_step = script(WF, 'build', 'Clear old release output')
tmp_clear = pathlib.Path(tempfile.mkdtemp(prefix='wfclear-'))
(tmp_clear / 'release').mkdir(); (tmp_clear / 'release' / 'stale.zip').write_text('x')
(tmp_clear / 'release-meta').mkdir(); (tmp_clear / 'release-meta' / 'stale.json').write_text('{}')
run_script(clear_step, tmp_clear, {}, 0, 'clear old release output')
check_script(not (tmp_clear / 'release').exists() and not (tmp_clear / 'release-meta').exists(), 'clear old release output removes directories')
tools_step = script(WF, 'build', 'Check build tools')
run_script(tools_step, ROOT, {}, 0, 'build tools ok')

# 4. Cache env guard
cache = script(WF, 'build', 'Configure shared build cache')
tmp = pathlib.Path(tempfile.mkdtemp(prefix='wfcache-'))
genv = tmp / 'github_env'
genv.write_text('')
run_script(cache, tmp, {'GITHUB_ENV': str(genv), 'SHARED_SSTATE_DIR': '/srv/sstate', 'SHARED_DL_DIR': ''}, 0, 'cache ok')
check_script(genv.read_text() == 'SSTATE_DIR=/srv/sstate\n', 'cache writes only set var')
run_script(cache, tmp, {'GITHUB_ENV': str(genv), 'SHARED_SSTATE_DIR': 'relative/path', 'SHARED_DL_DIR': ''}, 1, 'cache relative fails')

# 5. Build check/prepare with synthetic deploy data
def make_build_dir():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='wfbuild-'))
    os.symlink(ROOT / 'scripts', tmp / 'scripts')
    os.symlink(ROOT / 'docs', tmp / 'docs')
    deploy = tmp / 'build/tmp/deploy/images/superbird'
    deploy.mkdir(parents=True)
    (tmp / 'build-release-info.json').write_text(json.dumps({
        'schema': 1, 'source': 'github-actions', 'tag': 'prod-image-2027-01-15', 'commit': 'a' * 40,
        'ref': 'refs/heads/main', 'release_set': 'all', 'built_at': '2027-01-15T00:00:00Z',
        'workflow_run_url': 'https://github.com/example/muse-thing/actions/runs/42'
    }))
    for image in ('dev', 'prod'):
        shutil.copy(OK_ZIP, deploy / f'musething-{image}-image-superbird-flashthing.zip')
    for name in ('musething-update-dev-superbird.swu', 'musething-update-dev-delta-superbird.swu',
                 'musething-update-prod-superbird.swu', 'musething-update-prod-delta-superbird.swu'):
        (deploy / name).write_bytes(('ota ' + name).encode())
    return tmp

check_build = script(WF, 'build', 'Check flashable ZIPs')
prepare = script(WF, 'build', 'Prepare release files')
btd = make_build_dir()
run_script(check_build, btd, {'RELEASE_SET': 'all'}, 0, 'check zips all')
run_script(prepare, btd, {'RELEASE_SET': 'all'}, 0, 'prepare all')
rinfo = json.loads((btd / 'release-meta/release-info.json').read_text())
check_script(set(rinfo['images']) == {'dev', 'prod'}, 'release info images')
check_script(len(rinfo['ota']) == 4, 'release info ota count')
for name in list(rinfo['ota']) + [v['asset'] for v in rinfo['images'].values()]:
    check_script((btd / 'release' / name).is_file() and (btd / 'release' / f'{name}.sha256').is_file(), f'asset and checksum {name}')
result = subprocess.run('cd release && sha256sum -c *.sha256', shell=True, cwd=btd, capture_output=True, text=True)
check_script(result.returncode == 0, 'sha256sum -c release')
btd_bad = make_build_dir()
(btd_bad / 'build/tmp/deploy/images/superbird/musething-update-prod-delta-superbird.swu').unlink()
run_script(prepare, btd_bad, {'RELEASE_SET': 'all'}, 1, 'prepare missing OTA fails')
btd_noenv = make_build_dir()
shutil.copy(NO_ENV_ZIP, btd_noenv / 'build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip')
run_script(check_build, btd_noenv, {'RELEASE_SET': 'dev'}, 1, 'check ZIP without env fails')
btd_dev = pathlib.Path(tempfile.mkdtemp(prefix='wfdev-'))
os.symlink(ROOT / 'scripts', btd_dev / 'scripts')
os.symlink(ROOT / 'docs', btd_dev / 'docs')
deploy_dev = btd_dev / 'build/tmp/deploy/images/superbird'; deploy_dev.mkdir(parents=True)
(btd_dev / 'build-release-info.json').write_text(json.dumps({'schema': 1, 'source': 'github-actions', 'tag': 'dev-image-2027-01-15', 'commit': 'a' * 40, 'ref': 'refs/heads/main', 'release_set': 'dev', 'built_at': '2027-01-15T00:00:00Z', 'workflow_run_url': 'https://github.com/example/muse-thing/actions/runs/42'}))
shutil.copy(OK_ZIP, deploy_dev / 'musething-dev-image-superbird-flashthing.zip')
run_script(check_build, btd_dev, {'RELEASE_SET': 'dev'}, 0, 'check dev only')
run_script(prepare, btd_dev, {'RELEASE_SET': 'dev'}, 0, 'prepare dev only')
dev_info = json.loads((btd_dev / 'release-meta/release-info.json').read_text())
check_script(set(dev_info['images']) == {'dev'} and dev_info['ota'] == [], 'dev only info')

# 6. Manifest generation
manifest_step = script(WF, 'publish', 'Generate release manifest')
run_script(manifest_step, btd, {'HARDWARE_VERIFIED': 'false', 'HARDWARE_EVIDENCE_URL': ''}, 0, 'manifest unverified')
m = json.loads((btd / 'release/musething-dev-image-manifest.json').read_text())
check_script(m['hardwareVerified'] is False and m['hardwareEvidenceUrl'] is None and m['asset'].endswith('.zip'), 'manifest fields')
check_script((btd / 'release/musething-prod-image-manifest.json').is_file(), 'prod manifest')
flasher_core = (ROOT / 'docs/flasher/flasher-core.js').as_uri()
node_script = f"""
import {{ readFileSync }} from "node:fs";
import {{ parseReleaseManifest }} from "{flasher_core}";
for (const image of ["dev", "prod"]) {{
  const m = parseReleaseManifest(readFileSync(`release/musething-${{image}}-image-manifest.json`, "utf8"));
  if (!m.sha256 || m.image !== image) throw new Error("bad manifest");
}}
"""
node_check = subprocess.run(['node', '--input-type=module', '-e', node_script], cwd=btd, capture_output=True, text=True)
check_script(node_check.returncode == 0, 'manifest parsed by flasher: ' + node_check.stderr)
run_script(manifest_step, btd, {'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': 'https://github.com/example/muse-thing/blob/main/docs/hardware-validation-runbook.md'}, 0, 'manifest verified')
m = json.loads((btd / 'release/musething-dev-image-manifest.json').read_text())
check_script(m['hardwareVerified'] is True and m['hardwareEvidenceUrl'].startswith('https://'), 'manifest verified fields')
run_script(manifest_step, btd, {'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': ''}, 1, 'manifest verified no url fails')

# 7. Changelog
changes_step = script(WF, 'publish', 'Build changelog')
compare_file = pathlib.Path(tempfile.mkdtemp()) / 'compare.json'
commits = [{'sha': f'{i:040x}', 'commit': {'message': ('fix **bold** <tag> ' + str(i) + '\n\nbody')}} for i in range(25)]
compare_file.write_text(json.dumps({'html_url': 'https://github.com/example/muse-thing/compare/dev-image-2026-12-01...' + 'a'*40, 'total_commits': 25, 'commits': commits}))
ctmp = pathlib.Path(tempfile.mkdtemp())
reset_log()
run_script(changes_step, ctmp, {'GH_TOKEN': 'x', 'RELEASE_TAG': 'dev-image-2027-01-15', 'GITHUB_REPOSITORY': 'example/muse-thing', 'GITHUB_SHA': 'a'*40, 'STUB_PREVIOUS_TAG': 'dev-image-2026-12-01', 'STUB_COMPARE_FILE': str(compare_file)}, 0, 'changelog ok')
changes = json.loads((ctmp / 'release-changes.json').read_text())
check_script(changes['previous_tag'] == 'dev-image-2026-12-01' and len(changes['commits']) == 25 and '\n' not in changes['commits'][0], 'changelog fields')
run_script(changes_step, ctmp, {'GH_TOKEN': 'x', 'RELEASE_TAG': 'dev-image-2027-01-15', 'GITHUB_REPOSITORY': 'example/muse-thing', 'GITHUB_SHA': 'a'*40, 'STUB_PREVIOUS_TAG': ''}, 0, 'changelog first')
check_script(json.loads((ctmp / 'release-changes.json').read_text()) == {'first_release': True}, 'changelog first json')
run_script(changes_step, ctmp, {'GH_TOKEN': 'x', 'RELEASE_TAG': 'dev-image-2027-01-15', 'GITHUB_REPOSITORY': 'example/muse-thing', 'GITHUB_SHA': 'a'*40, 'STUB_PREVIOUS_TAG': 'dev-image-2026-12-01', 'STUB_COMPARE_FAIL': '1'}, 0, 'changelog unavailable ok')
check_script(json.loads((ctmp / 'release-changes.json').read_text())['unavailable'] is True, 'changelog unavailable json')

# 8. Release notes
notes_step = script(WF, 'publish', 'Prepare release notes')
run_script(manifest_step, btd, {'HARDWARE_VERIFIED': 'false', 'HARDWARE_EVIDENCE_URL': ''}, 0, 'manifest reset')
btd.joinpath('release-changes.json').write_text(json.dumps(changes))
notes_env = {'RELEASE_SET': 'all', 'RELEASE_TAG': 'prod-image-2027-01-15', 'HARDWARE_VERIFIED': 'false', 'HARDWARE_EVIDENCE_URL': ''}
run_script(notes_step, btd, notes_env, 0, 'notes unverified')
notes = (btd / 'release-notes.md').read_text()
check_script('## Flashable images (first flash)' in notes and '## OTA updates' in notes and '## Hardware verification' in notes, 'notes sections')
check_script('**Not verified on Car Thing hardware.**' in notes, 'notes unverified warning')
check_script('## Changes since previous release' in notes and 'Previous release: [dev-image-2026-12-01]' in notes, 'notes changelog')
check_script('fix \\*\\*bold\\*\\* \\<tag\\> 0' in notes, 'notes markdown escaped')
check_script('... and 5 more commits in the compare link' in notes, 'notes commits truncated')
check_script('gh attestation verify musething-dev-image-superbird-flashthing.zip --repo example/muse-thing' in notes, 'notes attestation command')
run_script(notes_step, btd, {**notes_env, 'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': 'https://github.com/example/muse-thing/blob/main/docs/hardware-validation-runbook.md'}, 0, 'notes verified')
notes = (btd / 'release-notes.md').read_text()
check_script('Hardware validation was recorded for this release' in notes and '**Not verified on Car Thing hardware.**' not in notes, 'notes verified text')
btd.joinpath('release-changes.json').write_text(json.dumps({'first_release': True}))
run_script(notes_step, btd, notes_env, 0, 'notes first release')
check_script('first listed release' in (btd / 'release-notes.md').read_text(), 'notes first release text')
btd.joinpath('release-changes.json').write_text(json.dumps({'unavailable': True}))
run_script(notes_step, btd, notes_env, 0, 'notes unavailable')
check_script('previous release comparison was not available' in (btd / 'release-notes.md').read_text(), 'notes unavailable text')

# 9. Check downloaded files
check_downloaded = script(WF, 'publish', 'Check downloaded files')
run_script(check_downloaded, btd, {}, 0, 'check downloaded')
# 10. Tag target guard
tag_guard = script(WF, 'publish', 'Check release tag target')
tag_env = {'GH_TOKEN': 'x', 'RELEASE_TAG': 'prod-image-2027-01-15', 'GITHUB_REPOSITORY': 'example/muse-thing', 'GITHUB_SHA': 'a'*40}
run_script(tag_guard, btd, {**tag_env, 'STUB_TAG_MODE': 'missing'}, 0, 'tag missing ok')
run_script(tag_guard, btd, {**tag_env, 'STUB_TAG_MODE': 'same'}, 0, 'tag same ok')
run_script(tag_guard, btd, {**tag_env, 'STUB_TAG_MODE': 'annotated-same'}, 0, 'tag annotated same ok')
run_script(tag_guard, btd, {**tag_env, 'STUB_TAG_MODE': 'mismatch'}, 1, 'tag mismatch fails')
run_script(tag_guard, btd, {**tag_env, 'STUB_TAG_MODE': 'error'}, 1, 'tag API error fails')
# 11. Hardware marker validation
hw_validate = script(WF, 'publish', 'Validate hardware marker')
run_script(hw_validate, btd, {'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': ''}, 1, 'hw marker empty fails')
run_script(hw_validate, btd, {'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': 'http://example.com/x'}, 1, 'hw marker http fails')
run_script(hw_validate, btd, {'HARDWARE_VERIFIED': 'true', 'HARDWARE_EVIDENCE_URL': 'https://example.com/x'}, 0, 'hw marker https ok')
run_script(hw_validate, btd, {'HARDWARE_VERIFIED': 'false', 'HARDWARE_EVIDENCE_URL': ''}, 0, 'hw marker false ok')
# 12. Publish step
publish_step = script(WF, 'publish', 'Publish GitHub Release')
pub_env = {'GH_TOKEN': 'x', 'GITHUB_EVENT_NAME': 'workflow_dispatch', 'PRERELEASE_INPUT': 'true', 'RELEASE_SET': 'all', 'RELEASE_TAG': 'prod-image-2027-01-15', 'GITHUB_REPOSITORY': 'example/muse-thing', 'GITHUB_SHA': 'a'*40}
reset_log()
run_script(publish_step, btd, {**pub_env, 'STUB_TAG_MODE': 'missing', 'STUB_RELEASE_VIEW_EXIT': '1'}, 0, 'publish create')
log = stub_log()
check_script('release create prod-image-2027-01-15' in log and 'musething-dev-image-manifest.json' in log and '--prerelease' in log and '--target ' + 'a'*40 in log, 'publish create args: ' + log)
reset_log()
release_assets = sorted(p.name for p in (btd / 'release').iterdir()) + ['stale-asset.bin']
run_script(publish_step, btd, {**pub_env, 'PRERELEASE_INPUT': 'false', 'STUB_TAG_MODE': 'same', 'STUB_RELEASE_VIEW_EXIT': '0', 'STUB_RELEASE_ASSETS': '\n'.join(release_assets)}, 0, 'publish update')
log = stub_log()
check_script('release upload prod-image-2027-01-15' in log and '--clobber' in log and 'release edit prod-image-2027-01-15' in log and '--prerelease=false' in log, 'publish update args: ' + log)
check_script('release delete-asset prod-image-2027-01-15 stale-asset.bin --yes' in log, 'publish removes stale asset: ' + log)
check_script('release delete-asset prod-image-2027-01-15 musething-dev-image-superbird-flashthing.zip' not in log, 'publish keeps current assets')

# 13. Pages manifest step
pages_step = script(PAGES, 'deploy', 'Add latest dev image manifest')
ptmp = pathlib.Path(tempfile.mkdtemp())
(ptmp / 'docs/flasher').mkdir(parents=True)
run_script(pages_step, ptmp, {'GH_TOKEN': 'x', 'GITHUB_REPOSITORY': 'example/muse-thing', 'STUB_PAGES_TAG': 'dev-image-2027-01-15'}, 0, 'pages fetch ok')
check_script((ptmp / 'docs/flasher/latest-dev.json').is_file(), 'pages wrote latest-dev.json')
run_script(pages_step, ptmp, {'GH_TOKEN': 'x', 'GITHUB_REPOSITORY': 'example/muse-thing', 'STUB_PAGES_TAG': ''}, 0, 'pages no release ok')
check_script(not (ptmp / 'docs/flasher/latest-dev.json').exists(), 'pages removed latest-dev.json')

# 14. Workflow structure assertions
check_script(WF['jobs']['publish']['needs'] in ('build', ['build']), 'publish needs build')
check_script('dry_run' in WF['jobs']['publish']['if'], 'dry_run condition')
steps = WF['jobs']['publish']['steps']
names = [s.get('name') for s in steps]
check_script(names.index('Check release tag target') < names.index('Attest release files'), 'tag guard before attest')
check_script(names.index('Validate hardware marker') < names.index('Attest release files'), 'hw marker before attest')
attest = get_step(WF, 'publish', 'Attest release files')
check_script(attest['uses'] == 'actions/attest@v4' and attest['with']['subject-path'] == 'release/*', 'attest action')
perms = WF['jobs']['publish']['permissions']
check_script(perms.get('id-token') == 'write' and perms.get('attestations') == 'write' and perms.get('artifact-metadata') == 'write', 'attest permissions')
inputs = WF[True]['workflow_dispatch']['inputs']
for key in ('tag', 'prerelease', 'release_set', 'dry_run', 'clean_build', 'hardware_verified', 'hardware_evidence_url'):
    check_script(key in inputs, f'input {key}')
check_script(inputs['release_set']['options'] == ['dev', 'prod', 'all'], 'release_set options')
check_script(CI[True]['pull_request'] is None and CI['jobs']['checks']['runs-on'] == 'ubuntu-latest', 'ci workflow trigger/runner')
ci_steps = [step.get('name') for step in CI['jobs']['checks']['steps']]
check_script('Release workflow regression checks' in ci_steps, 'ci runs release workflow checks')
build_names = [step.get('name') for step in WF['jobs']['build']['steps']]
check_script(build_names.index('Clear old release output') < build_names.index('Check flashable ZIPs'), 'clear old release output before release checks')
print('ALL RELEASE WORKFLOW CHECKS PASSED')
