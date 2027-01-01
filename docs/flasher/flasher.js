import init, { FlashThing } from './vendor/flashthing/flashthing_wasm.js';
import { ZipArchive, normalizeZipPath } from './zip-reader.js';
import {
  CANCELLED_MESSAGE,
  Sha256,
  TOKEN_FILE_PATH,
  compareSha256,
  describeStep,
  formatBytes,
  formatDuration,
  formatRate,
  formatStepProgress,
  friendlyError,
  parseExpectedSha256,
  parseReleaseManifest,
  prepareTokenizedFlash,
  validateMeta,
  validateToken,
} from './flasher-core.js';

const $ = (id) => document.getElementById(id);
const els = {
  supportChip: $('support-chip'),
  supportText: $('support-text'),
  browserWarning: $('browser-warning'),
  dropzone: $('dropzone'),
  file: $('image-file'),
  fileTitle: $('file-title'),
  fileSub: $('file-sub'),
  fileError: $('file-error'),
  latestCard: $('latest-card'),
  latestTag: $('latest-tag'),
  latestMeta: $('latest-meta'),
  latestStatus: $('latest-status'),
  latestChecksum: $('latest-checksum'),
  latestDownload: $('latest-download'),
  useLatestChecksum: $('use-latest-checksum'),
  latestRelease: $('latest-release'),
  imageDetails: $('image-details'),
  metaName: $('meta-name'),
  metaVersion: $('meta-version'),
  metaDesc: $('meta-desc'),
  metaSteps: $('meta-steps'),
  metaPayload: $('meta-payload'),
  metaSha256: $('meta-sha256'),
  metaChecksumState: $('meta-checksum-state'),
  verifyBox: $('verify-box'),
  expectedSha256: $('expected-sha256'),
  checksumNote: $('checksum-note'),
  clearFile: $('clear-file'),
  tokenInput: $('token-input'),
  tokenReveal: $('token-reveal'),
  tokenError: $('token-error'),
  tokenNote: $('token-note'),
  doneTokenNote: $('done-token-note'),
  statusText: $('status-text'),
  startBtn: $('start-btn'),
  gesturePanel: $('gesture-panel'),
  gestureTitle: $('gesture-title'),
  gestureText: $('gesture-text'),
  gestureBtn: $('gesture-btn'),
  gestureCancel: $('gesture-cancel'),
  progressPanel: $('progress-panel'),
  stageText: $('stage-text'),
  progressPercent: $('progress-percent'),
  progressTrack: $('progress-track'),
  progressFill: $('progress-fill'),
  progressStep: $('progress-step'),
  progressRate: $('progress-rate'),
  donePanel: $('done-panel'),
  againBtn: $('again-btn'),
  errorPanel: $('error-panel'),
  errorText: $('run-error-text'),
  retryBtn: $('retry-btn'),
  logDetails: $('log-details'),
  logList: $('log-list'),
  logCount: $('log-count'),
};

const state = {
  phase: 'idle',
  active: false,
  file: null,
  archive: null,
  meta: null,
  metaText: '',
  sha256: '',
  latestManifest: null,
  tokenIncluded: false,
  flasher: null,
  totalSteps: 0,
  pendingGesture: null,
  lastStep: -1,
  loadToken: 0,
  cancelledByUser: false,
};

let logEntries = 0;
const seenEvents = new Set();

const MODE_LABELS = {
  normal: 'The device is booted normally, not in maskrom. Hold 1+4 and replug USB.',
  usb: 'The device is in USB mode. Hold 1+4 and replug USB if it is not in maskrom.',
  usbBurn: 'Maskrom burn mode detected.',
  fastboot: 'The device is in fastboot mode. Hold 1+4 and replug USB to enter maskrom.',
  notFound: 'Car Thing not found yet. Check the cable and maskrom mode.',
};

function usbAvailable() {
  return window.isSecureContext === true && typeof navigator !== 'undefined' && Boolean(navigator.usb);
}

function updateSupportUI() {
  const ok = usbAvailable();
  els.supportChip.classList.toggle('is-ok', ok);
  els.supportChip.classList.toggle('is-bad', !ok);
  els.supportText.textContent = ok ? 'WebUSB ready' : 'WebUSB unavailable';
  els.browserWarning.hidden = ok;
  if (!ok) els.startBtn.disabled = true;
}

function setStatus(text, tone = '') {
  els.statusText.textContent = text;
  if (tone) els.statusText.dataset.tone = tone;
  else delete els.statusText.dataset.tone;
}

function setProgress(percent) {
  const value = Number.isFinite(percent) ? Math.max(0, Math.min(100, percent)) : 0;
  els.progressFill.style.width = `${value}%`;
  els.progressTrack.setAttribute('aria-valuenow', String(Math.round(value)));
  els.progressPercent.textContent = `${Math.round(value)}%`;
}

function resetProgress(stage, stepText) {
  els.stageText.textContent = stage;
  els.progressStep.textContent = stepText;
  els.progressRate.textContent = '';
  setProgress(0);
}

function hideRunPanels() {
  els.gesturePanel.hidden = true;
  els.progressPanel.hidden = true;
  els.donePanel.hidden = true;
  els.errorPanel.hidden = true;
}

function clearLog() {
  els.logList.replaceChildren();
  const empty = document.createElement('li');
  empty.className = 'log-empty';
  empty.textContent = 'No events yet.';
  els.logList.append(empty);
  logEntries = 0;
  els.logCount.textContent = '0';
}

function addLog(message, tone = '') {
  if (logEntries === 0) els.logList.replaceChildren();
  const item = document.createElement('li');
  if (tone) item.classList.add(`is-${tone}`);
  const time = document.createElement('span');
  time.className = 'log-time';
  const now = new Date();
  time.textContent = [now.getHours(), now.getMinutes(), now.getSeconds()]
    .map((part) => String(part).padStart(2, '0'))
    .join(':');
  const text = document.createElement('span');
  text.className = 'log-message';
  text.textContent = message;
  item.append(time, text);
  els.logList.append(item);
  logEntries += 1;
  while (logEntries > 150) {
    const first = els.logList.querySelector('li:not(.log-empty)');
    if (!first) break;
    first.remove();
    logEntries -= 1;
  }
  els.logCount.textContent = String(logEntries);
  els.logList.scrollTop = els.logList.scrollHeight;
}

function addLogOnce(key, message) {
  if (seenEvents.has(key)) return;
  seenEvents.add(key);
  addLog(message);
}

function clearTokenFeedback() {
  els.tokenError.hidden = true;
  els.tokenError.textContent = '';
  els.tokenNote.hidden = true;
  els.tokenNote.textContent = '';
  els.tokenInput.removeAttribute('aria-invalid');
}

function showTokenError(message) {
  els.tokenNote.hidden = true;
  els.tokenError.textContent = message;
  els.tokenError.hidden = false;
  els.tokenInput.setAttribute('aria-invalid', 'true');
}

function updateTokenNote() {
  clearTokenFeedback();
  const raw = els.tokenInput.value.trim();
  if (!raw) return;
  try {
    validateToken(raw);
    els.tokenNote.textContent = 'Token looks valid. It will be added on first boot.';
    els.tokenNote.hidden = false;
  } catch {
    // Show errors only on blur or when the user clicks Flash Car Thing.
  }
}

function validateTokenOnBlur() {
  const raw = els.tokenInput.value.trim();
  if (!raw) {
    clearTokenFeedback();
    return;
  }
  try {
    validateToken(raw);
    updateTokenNote();
  } catch (error) {
    showTokenError(error.message);
  }
}

function tokenForFlash() {
  const raw = els.tokenInput.value.trim();
  if (!raw) {
    clearTokenFeedback();
    return '';
  }
  try {
    const token = validateToken(raw);
    clearTokenFeedback();
    els.tokenNote.textContent = 'Token looks valid. It will be added on first boot.';
    els.tokenNote.hidden = false;
    return token;
  } catch (error) {
    showTokenError(error.message);
    els.tokenInput.focus();
    return null;
  }
}

function toggleTokenReveal() {
  const show = els.tokenInput.type === 'password';
  els.tokenInput.type = show ? 'text' : 'password';
  els.tokenReveal.textContent = show ? 'Hide' : 'Show';
  els.tokenReveal.setAttribute('aria-pressed', show ? 'true' : 'false');
  els.tokenReveal.setAttribute('aria-label', show ? 'Hide Muse SDK token' : 'Show Muse SDK token');
}

function setTokenControlsDisabled(disabled) {
  els.tokenInput.disabled = disabled;
  els.tokenReveal.disabled = disabled;
}

function setChecksumControlsDisabled(disabled) {
  els.expectedSha256.disabled = disabled;
  els.useLatestChecksum.disabled = disabled;
}

function setChecksumNote(message, tone = '') {
  els.checksumNote.hidden = !message;
  els.checksumNote.textContent = message;
  els.checksumNote.classList.toggle('is-ok', tone === 'ok');
  els.checksumNote.classList.toggle('is-error', tone === 'error');
  els.checksumNote.classList.toggle('is-note', tone === 'note');
}

function updateChecksumState() {
  const raw = els.expectedSha256.value.trim();
  let expected = null;
  els.expectedSha256.removeAttribute('aria-invalid');
  if (raw) {
    try {
      expected = parseExpectedSha256(raw);
    } catch (error) {
      els.expectedSha256.setAttribute('aria-invalid', 'true');
      els.metaChecksumState.textContent = state.sha256 ? 'Invalid expected checksum' : '—';
      setChecksumNote(error.message, 'error');
      return false;
    }
  }
  if (!state.sha256) {
    els.metaChecksumState.textContent = expected ? 'Waiting for file' : '—';
    if (expected) setChecksumNote('Checksum ready. Select the image ZIP to compare it.', 'note');
    else setChecksumNote('');
    return true;
  }
  if (expected === null) {
    els.metaChecksumState.textContent = 'Not checked';
    setChecksumNote('Add the release checksum to verify this file.', 'note');
    return true;
  }
  const result = compareSha256(expected, state.sha256);
  if (result === 'match') {
    els.metaChecksumState.textContent = 'Matches expected checksum';
    setChecksumNote('Checksum matches. This file is identical to the release file.', 'ok');
    return true;
  }
  els.metaChecksumState.textContent = 'Does not match';
  setChecksumNote('The file does not match this checksum. Check that the full file downloaded from the release.', 'error');
  return false;
}

function refreshReadyState() {
  if (state.phase !== 'ready') return;
  const usbOk = usbAvailable();
  const checksumOk = updateChecksumState();
  els.startBtn.disabled = !usbOk || !checksumOk;
  if (!checksumOk) {
    setStatus('The image checksum does not match. Check the file and checksum.', 'error');
  } else if (!usbOk) {
    setStatus('Image checked. Open this page in desktop Chrome or Edge to flash.');
  } else {
    const checked = els.expectedSha256.value.trim() ? 'Image and checksum checked.' : 'Image checked. Checksum not checked.';
    setStatus(`${checked} Put the Car Thing in maskrom mode, then click Flash Car Thing.`);
  }
}

async function hashFile(file, onProgress) {
  const hash = new Sha256();
  const chunkSize = 4 * 1024 * 1024;
  let offset = 0;
  while (offset < file.size) {
    const end = Math.min(file.size, offset + chunkSize);
    const buffer = await file.slice(offset, end).arrayBuffer();
    hash.update(new Uint8Array(buffer));
    offset = end;
    if (onProgress) onProgress(offset, file.size);
  }
  return hash.hex();
}

function renderLatestManifest(manifest) {
  els.latestTag.textContent = manifest.tag;
  els.latestMeta.textContent = `v${manifest.version} · ${manifest.commit.slice(0, 8)} · ${formatBytes(manifest.size)}`;
  els.latestChecksum.textContent = manifest.sha256;
  els.latestDownload.href = manifest.assetUrl;
  els.latestRelease.href = manifest.releaseUrl;
  els.latestStatus.classList.toggle('is-verified', manifest.hardwareVerified);
  els.latestStatus.classList.toggle('is-unverified', !manifest.hardwareVerified);
  if (manifest.hardwareVerified) {
    els.latestStatus.textContent = 'Hardware verified';
    els.latestStatus.title = manifest.hardwareEvidenceUrl || '';
  } else {
    els.latestStatus.textContent = 'Not verified on hardware';
    els.latestStatus.removeAttribute('title');
  }
  els.latestCard.hidden = false;
}

async function loadLatestManifest() {
  try {
    const response = await fetch('./latest-dev.json', { cache: 'no-store' });
    if (!response.ok) {
      els.latestCard.hidden = true;
      return;
    }
    const manifest = parseReleaseManifest(await response.text());
    if (manifest.image !== 'dev') throw new Error('The release manifest is not for a dev image.');
    state.latestManifest = manifest;
    renderLatestManifest(manifest);
  } catch (error) {
    state.latestManifest = null;
    els.latestCard.hidden = true;
    console.warn('Latest release info is not available:', error?.message || error);
  }
}

function useLatestChecksum() {
  if (!state.latestManifest) return;
  els.expectedSha256.value = state.latestManifest.sha256;
  els.verifyBox.open = true;
  if (state.phase === 'ready') {
    refreshReadyState();
  } else {
    updateChecksumState();
    setStatus('Latest checksum added. Select the image ZIP to compare it.');
  }
  addLog(`Using the checksum from latest release ${state.latestManifest.tag}.`);
}

function clearTokenInput() {
  els.tokenInput.value = '';
  els.tokenInput.type = 'password';
  els.tokenReveal.textContent = 'Show';
  els.tokenReveal.setAttribute('aria-pressed', 'false');
  els.tokenReveal.setAttribute('aria-label', 'Show Muse SDK token');
  clearTokenFeedback();
}

function memoryHandle(bytes) {
  let offset = 0;
  return {
    size: bytes.length,
    async read(length) {
      if (!Number.isInteger(length) || length < 0) {
        throw new Error('Invalid Muse SDK token payload read.');
      }
      if (offset + length > bytes.length) {
        throw new Error('Muse SDK token payload read past its end.');
      }
      const chunk = bytes.slice(offset, offset + length);
      offset += length;
      return chunk;
    },
  };
}

async function loadImage(file) {
  if (!file || state.active) return;
  const token = ++state.loadToken;
  cleanupFlasher();
  state.phase = 'loading';
  state.file = null;
  state.archive = null;
  state.meta = null;
  state.metaText = '';
  state.sha256 = '';
  state.tokenIncluded = false;
  state.pendingGesture = null;
  state.cancelledByUser = false;

  els.doneTokenNote.hidden = true;
  hideRunPanels();
  els.logDetails.open = false;
  clearLog();
  els.fileError.hidden = true;
  els.fileError.textContent = '';
  els.imageDetails.hidden = true;
  els.clearFile.hidden = true;
  els.metaSha256.textContent = '—';
  els.metaChecksumState.textContent = '—';
  els.dropzone.classList.remove('is-selected', 'is-invalid', 'is-dragover');
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  els.fileTitle.textContent = file.name;
  els.fileSub.textContent = 'Checking the ZIP file…';
  setStatus('Checking the selected image and checksum…');

  try {
    if (!/\.zip$/i.test(file.name)) throw new Error('Choose a .zip file from the build output.');
    if (file.size === 0) throw new Error('This file is empty.');
    const archive = await ZipArchive.fromBlob(file);
    if (token !== state.loadToken) return;
    const metaEntry = archive.get('meta.json');
    if (!metaEntry) {
      throw new Error('This ZIP has no meta.json at its root. Choose the musething-dev-image-superbird-flashthing.zip file.');
    }
    if (metaEntry.uncompressedSize > 1024 * 1024) {
      throw new Error('meta.json is too large to be a FlashThing image.');
    }
    const metaBytes = await archive.readAll('meta.json');
    if (token !== state.loadToken) return;
    let metaText;
    try {
      metaText = new TextDecoder('utf-8', { fatal: true }).decode(metaBytes);
    } catch {
      throw new Error('meta.json is not valid UTF-8 text.');
    }
    let meta;
    try {
      meta = JSON.parse(metaText);
    } catch {
      throw new Error('meta.json is not valid JSON.');
    }
    const refs = validateMeta(meta, archive);
    if (token !== state.loadToken) return;

    const payloadBytes = refs.reduce((sum, ref) => sum + archive.get(ref).uncompressedSize, 0);

    els.fileSub.textContent = 'Computing SHA-256…';
    setStatus('Computing the file checksum on this computer…');
    const digest = await hashFile(file, (done, total) => {
      if (token !== state.loadToken) return;
      els.fileSub.textContent = `Computing SHA-256 · ${Math.round((done / total) * 100)}%`;
    });
    if (token !== state.loadToken) return;

    state.file = file;
    state.archive = archive;
    state.meta = meta;
    state.metaText = metaText;
    state.sha256 = digest;
    els.metaName.textContent = meta.name;
    els.metaVersion.textContent = meta.version;
    els.metaDesc.textContent = meta.description;
    els.metaDesc.title = meta.description;
    els.metaSteps.textContent = String(meta.steps.length);
    els.metaPayload.textContent = `${refs.length} file${refs.length === 1 ? '' : 's'} · ${formatBytes(payloadBytes)}`;
    els.metaSha256.textContent = digest;
    els.dropzone.classList.add('is-selected');
    els.fileTitle.textContent = file.name;
    els.fileSub.textContent = `${formatBytes(file.size)} · ready to flash`;
    els.clearFile.hidden = false;
    els.imageDetails.hidden = false;
    els.file.value = '';
    state.phase = 'ready';
    refreshReadyState();
  } catch (error) {
    if (token !== state.loadToken) return;
    state.phase = 'idle';
    els.file.value = '';
    els.dropzone.classList.add('is-invalid');
    els.fileSub.textContent = 'Choose a different ZIP file.';
    els.fileError.textContent = error?.message || String(error);
    els.fileError.hidden = false;
    els.startBtn.disabled = true;
    setStatus('The selected file could not be used.');
    console.error(error);
  }
}

function cleanupFlasher() {
  if (!state.flasher) return;
  try {
    state.flasher.free();
  } catch {
    // The flasher may already be freed after an error.
  }
  state.flasher = null;
}

function waitForGesture(reason) {
  return new Promise((resolve, reject) => {
    const pending = { resolve, reject };
    state.pendingGesture = pending;
    const reconnect = reason === 'reconnect';
    els.gestureTitle.textContent = reconnect ? 'Reconnect the Car Thing' : 'Allow USB access';
    els.gestureText.textContent = reconnect
      ? 'The device restarted. Reconnect USB if needed, then click the button and choose the Amlogic device again.'
      : 'Click the button, then choose the Car Thing (GX-CHIP or 1b8e:c003) in the browser dialog.';
    els.gestureBtn.textContent = reconnect ? 'Reconnect Car Thing' : 'Choose Car Thing';
    els.gesturePanel.hidden = false;
    els.stageText.textContent = reconnect ? 'Reconnecting' : 'Choose device';
    els.progressStep.textContent = 'USB permission needed';
    els.progressRate.textContent = '';
    setStatus(
      reconnect
        ? 'Waiting to reconnect the Car Thing…'
        : 'Waiting for you to choose the Car Thing in the browser…',
      'busy',
    );
    addLog(reconnect ? 'Waiting for the Car Thing to reconnect…' : 'Waiting for USB device permission.');
    els.gestureBtn.focus();
  });
}

function acceptGesture() {
  const pending = state.pendingGesture;
  if (!pending) return;
  state.pendingGesture = null;
  els.gesturePanel.hidden = true;
  setStatus('Opening the browser USB chooser…', 'busy');
  pending.resolve();
}

function cancelGesture() {
  const pending = state.pendingGesture;
  if (!pending) return;
  state.pendingGesture = null;
  state.cancelledByUser = true;
  els.gesturePanel.hidden = true;
  pending.reject(new Error('USB device selection was cancelled.'));
}

function handleFlashEvent(event) {
  if (!event || typeof event !== 'object') return;
  try {
    switch (event.type) {
      case 'findingDevice':
        els.stageText.textContent = 'Finding device';
        addLogOnce('finding', 'Looking for the Car Thing…');
        break;
      case 'deviceMode': {
        const mode = typeof event.mode === 'string' ? event.mode : 'notFound';
        const message = MODE_LABELS[mode] || `Device mode: ${mode}`;
        els.progressStep.textContent = message;
        addLogOnce(`mode:${mode}`, message);
        break;
      }
      case 'connecting':
        els.stageText.textContent = 'Connecting';
        setStatus('Connecting to the Car Thing…', 'busy');
        addLogOnce('connecting', 'Connecting to the Car Thing…');
        break;
      case 'connected':
        els.stageText.textContent = 'Connected';
        setStatus('Connected to the Car Thing.', 'busy');
        addLogOnce('connected', 'Connected to the Car Thing.');
        break;
      case 'bl2Boot':
        els.stageText.textContent = 'Booting bootloader';
        setStatus('Starting the bootloader…', 'busy');
        addLogOnce('bl2', 'Booting the bootloader (BL2)…');
        break;
      case 'resetting':
        els.stageText.textContent = 'Resetting device';
        setStatus('Resetting the Car Thing…', 'busy');
        addLogOnce('resetting', 'Resetting the Car Thing…');
        break;
      case 'step': {
        const step = Number.isFinite(event.step) ? event.step : state.lastStep + 1;
        const total = state.totalSteps;
        const label = describeStep(event.data);
        els.stageText.textContent = label;
        els.progressStep.textContent = formatStepProgress(step, total);
        els.progressRate.textContent = '';
        setProgress(0);
        if (step !== state.lastStep) {
          state.lastStep = step;
          addLog(total ? `Step ${step}/${total}: ${label}` : `Step ${step}: ${label}`);
        }
        break;
      }
      case 'flashProgress': {
        const data = event.data || {};
        const percent = Number(data.percent);
        if (Number.isFinite(percent)) setProgress(percent);
        const parts = [];
        const eta = Number(data.eta);
        if (Number.isFinite(eta) && eta > 0) parts.push(`~${formatDuration(eta)} left`);
        const rate = formatRate(Number(data.rate || data.avgRate));
        if (rate) parts.push(rate);
        els.progressRate.textContent = parts.join(' · ');
        break;
      }
      default:
        break;
    }
  } catch (error) {
    console.error('Could not handle FlashThing event', error);
  }
}

function finishWithError(error) {
  state.active = false;
  state.phase = 'error';
  state.pendingGesture = null;
  cleanupFlasher();
  console.error(error);
  els.gesturePanel.hidden = true;
  els.donePanel.hidden = true;
  els.errorText.textContent = state.cancelledByUser ? CANCELLED_MESSAGE : friendlyError(error);
  els.errorPanel.hidden = false;
  els.file.disabled = false;
  els.clearFile.disabled = false;
  setTokenControlsDisabled(false);
  setChecksumControlsDisabled(false);
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  els.progressRate.textContent = '';
  setStatus('Flash stopped. Check the message below and try again.', 'error');
  if (state.cancelledByUser) addLog('Cancelled by user.');
  else addLog(`Error: ${error?.message || String(error)}`, 'error');
  els.retryBtn.focus();
}

async function startFlash() {
  if (state.phase !== 'ready' || !state.archive || !state.meta || !state.metaText || !usbAvailable()) return;
  if (!updateChecksumState()) {
    refreshReadyState();
    return;
  }
  const token = tokenForFlash();
  if (token === null) {
    setStatus('The Muse SDK token is not valid. Check the field above.', 'error');
    return;
  }
  cleanupFlasher();
  state.phase = 'starting';
  state.active = true;
  state.totalSteps = 0;
  state.pendingGesture = null;
  state.lastStep = -1;
  state.cancelledByUser = false;
  state.tokenIncluded = false;
  seenEvents.clear();

  hideRunPanels();
  els.doneTokenNote.hidden = true;
  els.file.disabled = true;
  els.clearFile.disabled = true;
  setTokenControlsDisabled(true);
  setChecksumControlsDisabled(true);
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flashing…';
  els.progressPanel.hidden = false;
  els.logDetails.open = true;
  clearLog();
  resetProgress('Loading flasher…', 'Starting');
  setStatus('Loading FlashThing WebUSB…', 'busy');
  addLog(`Prepared ${state.file.name}.`);
  addLog(`SHA-256: ${state.sha256}`);
  if (els.expectedSha256.value.trim()) addLog('Release checksum matches this file.');

  try {
    await init();
    if (!state.active) return;
    addLog('FlashThing WebUSB ready.');
    const archive = state.archive;
    let metaText = state.metaText;
    let tokenBlock = null;
    if (token) {
      addLog('Preparing the Muse SDK token for this flash.');
      const prepared = await prepareTokenizedFlash(state.meta, archive, token);
      metaText = prepared.metaText;
      tokenBlock = prepared.block;
      validateMeta(prepared.meta, {
        get: (path) => (path === TOKEN_FILE_PATH ? { name: TOKEN_FILE_PATH } : archive.get(path)),
        assertReadable: (entry) => {
          if (entry.name !== TOKEN_FILE_PATH) archive.assertReadable(entry);
        },
      });
      state.tokenIncluded = true;
      addLog(`Muse SDK token step added at LBA ${prepared.tokenLba}.`);
    }
    const flasher = new FlashThing((event) => handleFlashEvent(event), {
      readAll: (path) => {
        if (tokenBlock && normalizeZipPath(path) === TOKEN_FILE_PATH) {
          return Promise.resolve(tokenBlock.slice());
        }
        return archive.readAll(path);
      },
      open: (path) => {
        if (tokenBlock && normalizeZipPath(path) === TOKEN_FILE_PATH) {
          return Promise.resolve(memoryHandle(tokenBlock));
        }
        return archive.open(path);
      },
      awaitGesture: (reason) => waitForGesture(reason),
      fastboot: false,
      logLevelDirective: 'warn',
    });
    state.flasher = flasher;

    addLog('Opening the image metadata.');
    await flasher.openJson(metaText);
    if (!state.active) return;
    state.totalSteps = flasher.getNumSteps();
    state.phase = 'flashing';
    els.stageText.textContent = 'Starting flash…';
    els.progressStep.textContent = state.totalSteps
      ? formatStepProgress(0, state.totalSteps)
      : 'Connected';
    setProgress(0);
    setStatus('Flashing. Keep the Car Thing connected and do not close this tab.', 'busy');
    addLog(`Connected. ${state.totalSteps} step${state.totalSteps === 1 ? '' : 's'} to run.`);

    await flasher.flash();
    if (!state.active) return;
    state.active = false;
    state.phase = 'done';
    state.pendingGesture = null;
    els.gesturePanel.hidden = true;
    setProgress(100);
    els.stageText.textContent = 'Flash complete';
    els.progressStep.textContent = state.totalSteps
      ? `${state.totalSteps} of ${state.totalSteps} steps`
      : 'Done';
    els.progressRate.textContent = '';
    els.errorPanel.hidden = true;
    els.donePanel.hidden = false;
    els.doneTokenNote.hidden = !state.tokenIncluded;
    clearTokenInput();
    els.file.disabled = false;
    els.clearFile.disabled = false;
    setChecksumControlsDisabled(false);
    els.startBtn.textContent = 'Flash Car Thing';
    setStatus('Flash complete. The Car Thing will restart.', 'ok');
    addLog('Flash complete.');
    if (state.tokenIncluded) {
      addLog('Muse SDK token staged. The device imports it on first boot and erases the staged copy.');
    }
    els.againBtn.focus();
  } catch (error) {
    if (state.active) finishWithError(error);
  } finally {
    cleanupFlasher();
  }
}

function returnToReady() {
  if (!state.archive || !state.metaText) {
    resetAll();
    return;
  }
  cleanupFlasher();
  state.phase = 'ready';
  state.active = false;
  state.pendingGesture = null;
  state.cancelledByUser = false;
  state.lastStep = -1;
  state.totalSteps = 0;
  state.tokenIncluded = false;
  els.errorPanel.hidden = true;
  els.donePanel.hidden = true;
  els.doneTokenNote.hidden = true;
  els.gesturePanel.hidden = true;
  els.progressPanel.hidden = true;
  els.file.disabled = false;
  els.clearFile.disabled = false;
  setTokenControlsDisabled(false);
  setChecksumControlsDisabled(false);
  els.startBtn.textContent = 'Flash Car Thing';
  refreshReadyState();
  els.startBtn.focus();
}

function resetAll() {
  state.loadToken += 1;
  cleanupFlasher();
  state.phase = 'idle';
  state.active = false;
  state.file = null;
  state.archive = null;
  state.meta = null;
  state.metaText = '';
  state.sha256 = '';
  state.tokenIncluded = false;
  state.totalSteps = 0;
  state.pendingGesture = null;
  state.lastStep = -1;
  state.cancelledByUser = false;
  els.file.value = '';
  els.file.disabled = false;
  els.clearFile.disabled = false;
  els.clearFile.hidden = true;
  els.doneTokenNote.hidden = true;
  clearTokenInput();
  setTokenControlsDisabled(false);
  setChecksumControlsDisabled(false);
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  hideRunPanels();
  els.logDetails.open = false;
  clearLog();
  els.imageDetails.hidden = true;
  els.fileError.hidden = true;
  els.fileError.textContent = '';
  els.metaSha256.textContent = '—';
  els.metaChecksumState.textContent = '—';
  els.expectedSha256.value = '';
  els.expectedSha256.removeAttribute('aria-invalid');
  els.verifyBox.open = false;
  setChecksumNote('');
  els.dropzone.classList.remove('is-selected', 'is-invalid', 'is-dragover');
  els.fileTitle.textContent = 'Select image ZIP';
  els.fileSub.textContent = 'Read in this tab. Nothing is uploaded.';
  resetProgress('Preparing…', 'Waiting for device');
  setStatus('Choose a dev image ZIP to begin.');
  els.file.focus();
}

function setupDropzone() {
  for (const type of ['dragenter', 'dragover']) {
    els.dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      if (state.active) return;
      els.dropzone.classList.add('is-dragover');
    });
  }
  for (const type of ['dragleave', 'drop']) {
    els.dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      els.dropzone.classList.remove('is-dragover');
    });
  }
  els.dropzone.addEventListener('drop', (event) => {
    if (state.active) return;
    const file = event.dataTransfer?.files?.[0];
    if (file) loadImage(file);
  });
}

function initPage() {
  updateSupportUI();
  setupDropzone();
  clearLog();
  els.file.addEventListener('change', () => {
    const file = els.file.files?.[0];
    if (file) loadImage(file);
  });
  els.startBtn.addEventListener('click', () => {
    startFlash();
  });
  els.tokenInput.addEventListener('input', updateTokenNote);
  els.tokenInput.addEventListener('blur', validateTokenOnBlur);
  els.tokenReveal.addEventListener('click', toggleTokenReveal);
  els.expectedSha256.addEventListener('input', () => {
    if (state.phase === 'ready') refreshReadyState();
    else updateChecksumState();
  });
  els.useLatestChecksum.addEventListener('click', useLatestChecksum);
  els.gestureBtn.addEventListener('click', acceptGesture);
  els.gestureCancel.addEventListener('click', cancelGesture);
  els.clearFile.addEventListener('click', () => {
    if (!state.active) resetAll();
  });
  els.againBtn.addEventListener('click', resetAll);
  els.retryBtn.addEventListener('click', returnToReady);
  window.addEventListener('beforeunload', (event) => {
    if (!state.active) return;
    event.preventDefault();
    event.returnValue = '';
  });
  loadLatestManifest();
}

initPage();
