import init, { FlashThing } from './vendor/flashthing/flashthing_wasm.js';
import { ZipArchive } from './zip-reader.js';
import {
  CANCELLED_MESSAGE,
  describeStep,
  formatBytes,
  formatDuration,
  formatRate,
  formatStepProgress,
  friendlyError,
  validateMeta,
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
  imageDetails: $('image-details'),
  metaName: $('meta-name'),
  metaVersion: $('meta-version'),
  metaDesc: $('meta-desc'),
  metaSteps: $('meta-steps'),
  metaPayload: $('meta-payload'),
  clearFile: $('clear-file'),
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
  metaText: '',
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

async function loadImage(file) {
  if (!file || state.active) return;
  const token = ++state.loadToken;
  cleanupFlasher();
  state.phase = 'loading';
  state.file = null;
  state.archive = null;
  state.metaText = '';
  state.pendingGesture = null;
  state.cancelledByUser = false;

  hideRunPanels();
  els.logDetails.open = false;
  clearLog();
  els.fileError.hidden = true;
  els.fileError.textContent = '';
  els.imageDetails.hidden = true;
  els.clearFile.hidden = true;
  els.dropzone.classList.remove('is-selected', 'is-invalid', 'is-dragover');
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  els.fileTitle.textContent = file.name;
  els.fileSub.textContent = 'Checking the ZIP file…';
  setStatus('Checking the selected image…');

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

    state.file = file;
    state.archive = archive;
    state.metaText = metaText;
    els.metaName.textContent = meta.name;
    els.metaVersion.textContent = meta.version;
    els.metaDesc.textContent = meta.description;
    els.metaDesc.title = meta.description;
    els.metaSteps.textContent = String(meta.steps.length);
    els.metaPayload.textContent = `${refs.length} file${refs.length === 1 ? '' : 's'} · ${formatBytes(payloadBytes)}`;
    els.dropzone.classList.add('is-selected');
    els.fileTitle.textContent = file.name;
    els.fileSub.textContent = `${formatBytes(file.size)} · ready to flash`;
    els.clearFile.hidden = false;
    els.imageDetails.hidden = false;
    els.file.value = '';
    state.phase = 'ready';
    const ok = usbAvailable();
    els.startBtn.disabled = !ok;
    setStatus(
      ok
        ? 'Image checked. Put the Car Thing in maskrom mode, then click Flash Car Thing.'
        : 'Image checked. Open this page in desktop Chrome or Edge to flash.',
    );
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
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  els.progressRate.textContent = '';
  setStatus('Flash stopped. Check the message below and try again.', 'error');
  if (state.cancelledByUser) addLog('Cancelled by user.');
  else addLog(`Error: ${error?.message || String(error)}`, 'error');
  els.retryBtn.focus();
}

async function startFlash() {
  if (state.phase !== 'ready' || !state.archive || !state.metaText || !usbAvailable()) return;
  cleanupFlasher();
  state.phase = 'starting';
  state.active = true;
  state.totalSteps = 0;
  state.pendingGesture = null;
  state.lastStep = -1;
  state.cancelledByUser = false;
  seenEvents.clear();

  hideRunPanels();
  els.file.disabled = true;
  els.clearFile.disabled = true;
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flashing…';
  els.progressPanel.hidden = false;
  els.logDetails.open = true;
  clearLog();
  resetProgress('Loading flasher…', 'Starting');
  setStatus('Loading FlashThing WebUSB…', 'busy');
  addLog(`Prepared ${state.file.name}.`);

  try {
    await init();
    if (!state.active) return;
    addLog('FlashThing WebUSB ready.');
    const archive = state.archive;
    const flasher = new FlashThing((event) => handleFlashEvent(event), {
      readAll: (path) => archive.readAll(path),
      open: (path) => archive.open(path),
      awaitGesture: (reason) => waitForGesture(reason),
      fastboot: false,
      logLevelDirective: 'warn',
    });
    state.flasher = flasher;

    addLog('Opening the image metadata.');
    await flasher.openJson(state.metaText);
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
    els.file.disabled = false;
    els.clearFile.disabled = false;
    els.startBtn.textContent = 'Flash Car Thing';
    setStatus('Flash complete. The Car Thing will restart.', 'ok');
    addLog('Flash complete.');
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
  els.errorPanel.hidden = true;
  els.donePanel.hidden = true;
  els.gesturePanel.hidden = true;
  els.progressPanel.hidden = true;
  els.file.disabled = false;
  els.clearFile.disabled = false;
  els.startBtn.textContent = 'Flash Car Thing';
  els.startBtn.disabled = !usbAvailable();
  setStatus(
    usbAvailable()
      ? 'Ready to flash. Put the Car Thing in maskrom mode, then click Flash Car Thing.'
      : 'WebUSB is not available in this browser.',
  );
  els.startBtn.focus();
}

function resetAll() {
  state.loadToken += 1;
  cleanupFlasher();
  state.phase = 'idle';
  state.active = false;
  state.file = null;
  state.archive = null;
  state.metaText = '';
  state.totalSteps = 0;
  state.pendingGesture = null;
  state.lastStep = -1;
  state.cancelledByUser = false;
  els.file.value = '';
  els.file.disabled = false;
  els.clearFile.disabled = false;
  els.clearFile.hidden = true;
  els.startBtn.disabled = true;
  els.startBtn.textContent = 'Flash Car Thing';
  hideRunPanels();
  els.logDetails.open = false;
  clearLog();
  els.imageDetails.hidden = true;
  els.fileError.hidden = true;
  els.fileError.textContent = '';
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
}

initPage();
