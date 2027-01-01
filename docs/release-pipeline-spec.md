# Release pipeline follow-up spec and plan

Updated 2027-01-01. This document specifies the follow-up work after the first
dev-image release workflow. It covers eleven items and their serial execution
order. Each item has acceptance criteria, file targets, failure behavior, and
manual checks that cannot run in this workspace.

## 1. Scope and constraints

In scope:

1. Run the release workflow for real and record the result.
2. Verify the release checksum in the browser flasher and show release facts.
3. Split the workflow into build and publish jobs.
4. Add fast pull-request checks, including a workflow dry run.
5. Embed build identity in the image and show it in Diagnostics and Settings.
6. Test the optional token block against each real built ZIP.
7. Publish a release manifest and show a latest-dev-image card in the flasher.
8. Publish the prod image and OTA `.swu` files on request.
9. Add runner disk guards, cleanup controls, shared cache settings, and a
   self-hosted runner setup helper.
10. Attest release files with GitHub artifact attestations and add an explicit
    hardware-verified marker.
11. Generate a short changelog with a compare link from the previous release.

Out of scope: a full Yocto build in this workspace, a live GitHub Actions run,
a GitHub Release or tag push, real signing keys, a browser USB flash, and
Car Thing hardware checks.

Workspace limits: this host has Python, Node, and network access for read-only
lookups. It has no Docker, kas, bitbake, Car Thing, or GitHub credentials for
this repository. No command here tells the truth about Yocto builds, release
uploads, or device behavior until those run on the right host.

## 2. End-to-end design

```text
source commit
  -> build job (release workflow)
       checkout, tag check, disk guard, cleanup, optional build prune
       write build-release-info.json
       kas-container build (dev, prod, or all)
       validate each flashable ZIP with flasher readers and token staging test
       copy assets to release/, write .sha256 files and release-info.json
       upload release artifact
  -> publish job (release workflow, skipped on dry_run)
       download release artifact
       verify checksums, validate tag-to-commit guard
       read dispatch inputs: prerelease, hardware_verified, evidence URL
       generate manifest files and release notes with previous-release diff
       attest release/* with GitHub artifact attestation
       create or update the GitHub Release, upload all files
  -> GitHub Pages workflow
       fetch latest dev manifest from releases
       copy it to docs/flasher/latest-dev.json
       deploy docs/
  -> browser flasher
       shows latest release facts and status
       hashes selected ZIP locally with SHA-256
       compares optional expected checksum; mismatch blocks Flash
  -> Car Thing
       imports staged token on first boot (hardware check still required)
```

`workflow_dispatch` also accepts `dry_run=true`, which stops after the build job
and publication is skipped. Tag pushes (`dev-image-*`) keep the dev-only path.

## 3. Data contracts

### 3.1 Release inputs

| Input | Type | Default | Rule |
| --- | --- | --- | --- |
| `tag` | string | none | Required on dispatch. Same character set as before: letters, digits, dot, dash, slash, underscore. |
| `prerelease` | boolean | `true` | Marks the release as a prerelease. |
| `release_set` | choice `dev`, `prod`, `all` | `dev` | `dev` builds only `musething-dev-image`; `prod` builds only `musething-prod-image`; `all` builds both images and all four OTA `.swu` targets. Tag pushes build `dev`. |
| `dry_run` | boolean | `false` | Build and validate, skip the publish job. |
| `clean_build` | boolean | `false` | Delete `build/` before building. Useful on self-hosted runners. |
| `hardware_verified` | boolean | `false` | Do not set true without evidence. |
| `hardware_evidence_url` | string | empty | Required `https://` URL when `hardware_verified=true`. Stored in release notes and manifests. |

### 3.2 Build identity file

Path in workspace: `build-release-info.json` (ignored by git). The recipe
installs it to `/etc/musething-build.json`. A local build without the file gets
`{"schema": 1, "source": "local"}`.

Fields: `schema` (1), `source` (`github-actions`), `tag`, `commit`, `ref`,
`release_set`, `built_at` (UTC ISO 8601), `workflow_run_url`.

Daemon contract: `GET /api/state` includes `system.build` with the parsed
fields, or `{}` when the file is missing or invalid. Secrets and paths never go
in this file.

### 3.3 Release artifact and manifest

The build job clears old `release/` and `release-meta/` directories, then
uploads two artifacts:

- `release-files` with a `release/` directory containing built flash ZIPs
  (`musething-dev-image-superbird-flashthing.zip`, and
  `musething-prod-image-superbird-flashthing.zip` when selected), built OTA
  files (`musething-update-*.swu` when `release_set=all`), and one
  `<filename>.sha256` per binary asset;
- `release-meta` with `release-info.json` and one `image-<image>.json` per
  built image. `release-info.json` records tag, commit, ref, release set,
  build time, workflow run URL, and per-image fields (`asset`, `version`,
  `description`, `size`, `sha256`, `token_lba`).

The publish job downloads both artifacts and generates one manifest per built
image, named `musething-dev-image-manifest.json` or
`musething-prod-image-manifest.json`.
The dev manifest schema (version 1):

```json
{
  "schema": 1,
  "image": "dev",
  "name": "Muse Thing dev image",
  "version": "1.0",
  "description": "FlashThing image description",
  "tag": "dev-image-2027-01-15",
  "commit": "0123456789abcdef...",
  "asset": "musething-dev-image-superbird-flashthing.zip",
  "assetUrl": "https://github.com/OWNER/REPO/releases/download/TAG/ASSET",
  "releaseUrl": "https://github.com/OWNER/REPO/releases/tag/TAG",
  "size": 123456789,
  "sha256": "64 lowercase hex chars",
  "builtAt": "2027-01-01T00:00:00Z",
  "workflowRunUrl": "https://github.com/OWNER/REPO/actions/runs/123",
  "releaseSet": "dev",
  "provenance": "github-attestation",
  "hardwareVerified": false,
  "hardwareEvidenceUrl": null
}
```

The Pages workflow copies the newest non-draft release's dev manifest to
`docs/flasher/latest-dev.json`. If no matching release exists, it removes that
file. The flasher treats a missing or invalid manifest as "no latest card" and
still allows a locally selected ZIP.

### 3.4 Flasher checksum rules

- Compute SHA-256 locally in 4 MiB slices while reading the selected file.
  This avoids loading the whole ZIP into memory.
- Show the full hash in the Image details area.
- Accept a bare 64-character hex digest or a `sha256sum` line
  (`<digest>  <filename>` or `<digest> *<filename>`).
- Mismatch disables `Flash Car Thing` and shows a clear error. A valid match
  shows a success note. Empty expected field leaves the flash allowed but says
  that the checksum is not checked.
- The latest-release card has a `Use this checksum` button that fills the
  expected field and rechecks the selected file.
- Hash and comparison text stay local; no token or file data leaves the page.

## 4. Serial work items

### Item 1. Run the workflow for real

Status: blocked (no remote run).

Specification: the workflow has not run on GitHub Actions. This workspace
cannot dispatch it because the branch is local and no repository credentials
are available. Complete the run on a runner with at least 50 GiB free disk and
enough time (see runbook Section 1.2). Record runner label, start/end time,
peak disk use, build result, ZIP version, and release URL in the runbook
evidence table.

Acceptance: a real run completes the build and publish jobs, the Release has
the ZIP, `.sha256`, manifest, and attestation, and the runbook says what ran
and what failed. If no runner is available, the run stays open and this spec
records that limit.

### Item 2. Checksum and release identity in the flasher

Status: done (local).

Specification:

- Add pure helpers to `docs/flasher/flasher-core.js`: streaming SHA-256,
  checksum parser, release manifest parser, and checksum comparison helper.
- Add streaming hash reading, expected-checksum UI state, and mismatch blocking
  to `docs/flasher/flasher.js`.
- Add the SHA-256 row, verify control, and latest-release card to
  `docs/flasher/index.html` and styles to `docs/flasher/flasher.css`.
- Extend Node tests for SHA-256 test vectors, multi-chunk updates, checksum
  parsing, manifest validation (including rejecting non-HTTPS URLs), and
  comparison states.

Acceptance: tests pass; a wrong checksum disables Flash; a correct checksum
shows a match; a missing manifest hides the card without breaking local use;
the page still makes no network request with the selected file or token.

### Item 3. Split build and publish

Status: done (local).

Specification: build job owns checkout, checks, Yocto build, validation, and
artifact upload. Publish job owns download, checksum recheck, tag guard,
notes, manifests, attestation, and `gh release` calls. Publish runs on
`ubuntu-latest` with a short timeout. `needs: build` makes a failed publish
re-runnable with "Re-run failed jobs" without repeating the build.

Acceptance: workflow parses with actionlint; simulated publish and build step
scripts run correctly with stub commands; no build secrets are available to
the publish job; the release update path still replaces assets on the same
commit and rejects a tag on another commit.

### Item 4. Fast pull-request checks

Status: done (local).

Specification: add `.github/workflows/ci.yml` on `pull_request`, pushes to
`main`, and `workflow_dispatch`. Steps: checkout, Python compileall, Python
unit tests, JS syntax check, flasher Node tests, shell syntax checks for
`scripts/*.sh`, and actionlint v1.7.12. Release workflow `dry_run=true` skips
publishing.

Acceptance: actionlint passes for every workflow; CI commands pass locally;
the release workflow has a documented way to test a build without creating a
release.

### Item 5. Build identity in the image and UI

Status: done (local).

Specification:

- `musething/system_info.py`: add `read_build_info()` and include `build` in
  `read_system()`.
- `musething/daemon.py`: `system.build` reaches the snapshot through
  `read_system()`.
- Settings → Hardware & system gets a Build row; Diagnostics gets a Build
  card. Both show tag or local source, short commit, and build time when
  present, without secrets.
- Recipe installs `/etc/musething-build.json` from
  `build-release-info.json`, or writes the local marker. Add the file to
  `FILES`.
- Workflow writes `build-release-info.json` before the build.
- `.gitignore` ignores the generated file.
- Tests cover valid, missing, and bad build-info files and the system snapshot
  field.

Acceptance: Python tests pass; diagnostics shows build values from a sample
file; simulator shows a clear local/unknown state; the file contains no secret
data.

### Item 6. Token block test on the real ZIP

Status: done (local).

Specification: add `scripts/check-flashable-zip.mjs`. It reads a built ZIP with
`ZipArchive`, calls `validateMeta`, runs `prepareTokenizedFlash` with a dummy
valid token, validates the provisioned metadata with the new token file
present, checks the block size, and writes optional JSON info for release
notes and manifest. Workflow runs `unzip -tq` and this script for every built
flash ZIP before upload.

Acceptance: the script passes on a synthetic ZIP and rejects a missing payload
or missing `env` partition; workflow step syntax is valid; the real image still
needs one hardware run to prove the token block location.

### Item 7. Release manifest and latest-dev card

Status: done (local).

Specification: build job writes `release-info.json`; publish job creates the
per-image manifest files with the schema above and uploads them as release
assets. `pages.yml` fetches the newest dev manifest on push, release events,
and manual runs. The flasher shows tag, version, commit, size, hardware status,
release and download links, and checksum; it handles 404 or bad JSON quietly.
The flasher validates URLs and never injects manifest HTML.

Acceptance: Node tests validate manifest parsing; the Pages workflow YAML
passes actionlint; a synthetic `latest-dev.json` renders the card in a browser
preview; absent manifest leaves the page usable.

### Item 8. Prod image and OTA release assets

Status: done (local).

Specification: `release_set` input as defined in Section 3.1. Build job selects
kas targets:

- `dev`: `kas-container build --target musething-dev-image kas/musething.yml`
- `prod`: `kas-container build --target musething-prod-image kas/musething.yml`
- `all`: `kas-container build kas/musething.yml` (all six configured targets)

For each built flash ZIP, run `unzip -tq` and `check-flashable-zip.mjs`. For
`all`, collect every `musething-update-*.swu` from the deploy directory,
require at least the dev and prod full and delta files by count and naming,
copy them into `release/`, and add `.sha256` checksums. Release notes list
first-flash ZIPs apart from OTA updates and state that OTA is unverified until
hardware validation passes.

Acceptance: workflow step syntax checks pass; a stub test with a synthetic
deploy directory produces the expected release file set for `dev`, `prod`, and
`all`; missing expected files fail before publish. Actual `.swu` builds stay
unverified in this workspace.

### Item 9. Runner guards, cleanup, cache, and setup helper

Status: done (local).

Specification:

- Workflow fails before the build when free disk is below 50 GiB, with a
  message that names `MUSETHING_BUILD_RUNNER`.
- Hosted cleanup stays as is. `clean_build=true` deletes `build/` before the
  build on any runner.
- Optional shared cache directories come from repository variables
  `MUSETHING_SSTATE_DIR` and `MUSETHING_DL_DIR`, forwarded only when set.
  `kas/musething.yml` forwards `SSTATE_DIR` and `DL_DIR` when present.
- Add `scripts/setup-ci-runner.sh`: a reviewed script that checks/installs
  Linux build prerequisites with apt on Debian/Ubuntu when run with `--install`,
  enforces Node.js 20 or newer, accepts Docker or Podman, and prints the GitHub
  self-hosted runner registration steps. The workflow also checks Node.js and
  the container engine before the build. It is not run on a real runner here.
- Runbook Section 1.2 lists these controls and cache variables.

Acceptance: shell syntax checks pass; disk guard can be tested with a fake low
value; the runner helper reports missing Node/Docker/Podman accurately; kas
config schema accepts null env entries; docs match workflow inputs.

### Item 10. Provenance attestation and hardware-verified marker

Status: done (local).

Specification:

- Publish job gets `id-token: write`, `attestations: write`, and
  `artifact-metadata: write`, then uses `actions/attest@v4` with
  `subject-path: release/*` before `gh release`.
- Release notes include `gh attestation verify <file> --repo OWNER/REPO`.
- Workflow validates `hardware_verified` and requires an `https://` evidence
  URL. Notes say verified with the URL only when true; otherwise they keep the
  "Not verified on Car Thing hardware" warning. Manifest carries the same two
  fields.
- Tag pushes and dispatch default to false.

Acceptance: actionlint passes; attestation step uses a pinned official action
version; release notes and manifest tests cover verified and unverified cases;
a real attestation still needs the first live workflow run.

### Item 11. Changelog and compare link from previous release

Status: done (local).

Specification: publish job looks up the newest non-draft release whose tag is
not the current tag. It calls the GitHub compare API from that tag to the built
commit, writes a short bullet list (up to 20 commits, first line only) under
"Changes since previous release", and adds a compare link. If no earlier
release exists or the API call fails, notes say changes are not listed and the
publish still proceeds. Commit text is plain text, not executed or parsed as
HTML.

Acceptance: stub test with a fake compare payload writes the expected bullets
and link; no previous release writes a clear fallback; shell syntax passes.

## 5. Failure and security rules

- Never publish a tag that points to a different commit.
- Never print tokens, GH tokens, or compare API data beyond commit subjects.
- A checksum mismatch in the flasher blocks Flash. A missing manifest never
  blocks a local ZIP.
- A failed checksum recheck, missing release asset, invalid manifest, failed
  attestation, or failed upload stops the publish job before release create or
  update where possible.
- `dry_run` never attests or publishes.
- `hardware_verified=true` without an HTTPS evidence URL fails validation.
- The token test uses a dummy token with the valid shape and never uses a real
  secret.
- Manifest and release URLs must use `https://`; the flasher does not set
  `href` from unvalidated input.

## 6. Verification plan

Automatic checks available here:

- `python3 -m compileall -q musething tests`
- `python3 -m unittest discover -s tests`
- `node --check web/app.js`
- `node --test tests/flasher-zip.test.mjs tests/flasher-core.test.mjs`
- `sh -n scripts/*.sh`, `bash -n` on bash scripts
- actionlint v1.7.12 on `.github/workflows/*.yml` (download binary in `/tmp`)
- extracted workflow shell snippets with `bash -n`
- Node tests of sha256 and manifest helpers
- `scripts/check-flashable-zip.mjs` against a synthetic ZIP
- `scripts/test-release-workflow.py` stub `gh` tests of workflow logic
  (also run by CI with PyYAML installed)
- browser preview of the flasher with synthetic ZIP and manifest, if browser
  controls are available

Checks that require another environment:

- real GitHub Actions build and release run
- Yocto image build, rootfs headroom, OTA `.swu` generation
- GitHub artifact attestation creation and `gh attestation verify`
- GitHub Pages manifest fetch from a real release
- browser WebUSB flash, token import on first boot, and Car Thing hardware

## 7. Serial execution order and status

| Order | Item | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Run workflow for real | blocked (no remote run) | actionlint, bash syntax, committed `scripts/test-release-workflow.py` stub harness, and CI workflow checks pass; runbook first-run checklist ready; no GitHub run possible here |
| 2 | Flasher checksum and release facts | done (local) | 24 Node tests pass; browser check passes for use-checksum, match, mismatch block, invalid input, and clearing; WebUSB flash still needs hardware |
| 3 | Split build and publish | done (local) | actionlint passes; harness checks publish `needs: build`, dry-run skip, create/update/upload args, and short publish job |
| 4 | Fast pull-request checks and dry run | done (local) | `ci.yml` parses and passes actionlint; harness validates workflow inputs and dry-run condition; no real pull request run yet |
| 5 | Build identity in image and UI | done (local) | Python tests (150 total, 9 skipped) pass; `node --check web/app.js` passes; recipe install and running image not built here |
| 6 | Token block test on real ZIP | done (local) | `scripts/check-flashable-zip.mjs` accepts a synthetic ZIP with LBA 20472 and rejects a ZIP without `env`; workflow calls it; real Yocto ZIP and first-boot token import blocked |
| 7 | Release manifest and latest-dev card | done (local) | Node `parseReleaseManifest` accepts generated dev/prod manifests; Pages stub fetches and removes `latest-dev.json`; browser shows card and hides it on 404; real Release/Pages fetch blocked |
| 8 | Prod image and OTA release assets | done (local) | harness checks dev-only and all sets, four OTA files plus `.sha256`, `sha256sum -c`, missing-OTA failure, cleared old release folders, and stale release asset removal; real prod/OTA build blocked |
| 9 | Runner guards, cleanup, cache, setup helper | done (local) | harness checks low-disk fail-fast, build tool check, cache env guard, and cleared release folders; helper enforces Node >= 20 and Docker/Podman; `sh -n`/`bash -n` pass; real hosted/self-hosted runner blocked |
| 10 | Attestation and hardware-verified marker | done (local) | actionlint passes permissions and `actions/attest@v4`; harness checks tag guard before attest, tag API errors fail closed, marker validation, verified/unverified manifests and notes; live attestation and `gh attestation verify` blocked |
| 11 | Changelog and compare link | done (local) | harness checks compare data, first release, unavailable fallback, escaped/truncated notes, and compare/previous links; real compare API blocked |

Update the table as work lands. A pending status means not started; done means
the local acceptance checks pass; blocked means code/docs are ready but only
another environment can finish the check. Checks run on 2027-01-01: Python
`unittest` (150 tests, 9 skipped), Node flasher tests (24 pass), `node --check`
on app and script files, actionlint v1.7.12 on all workflows, `sh -n` and
`bash -n` on shell scripts, YAML parse, workflow stub harness, and the browser
flasher check with a synthetic ZIP and manifest. No Yocto build, GitHub
Actions run, release, or hardware flash ran.
