import { normalizeZipPath } from './zip-reader.js';

const STEP_LABELS = {
  bulkcmd: 'Sending boot command',
  run: 'Starting code',
  writeSimpleMemory: 'Writing boot data',
  writeLargeMemory: 'Writing image data',
  writeAMLCData: 'Writing bootloader data',
  bl2Boot: 'Booting bootloader',
  restorePartition: 'Writing partition',
  writeBootPartition: 'Writing boot partition',
  writeUserArea: 'Writing disk image',
  writeEnv: 'Writing boot environment',
  log: 'Device message',
  wait: 'Waiting',
};

const UNSUPPORTED_STEP_TYPES = new Set([
  'identify',
  'bulkcmdStat',
  'readSimpleMemory',
  'readLargeMemory',
  'getBootAMLC',
  'validatePartitionSize',
]);

const SUPPORTED_STEP_TYPES = new Set([
  'bulkcmd',
  'run',
  'writeSimpleMemory',
  'writeLargeMemory',
  'writeAMLCData',
  'bl2Boot',
  'restorePartition',
  'writeBootPartition',
  'writeUserArea',
  'writeEnv',
  'log',
  'wait',
]);

const RETRY_HINT = 'Click Try again, then Flash Car Thing.';

export const CANCELLED_MESSAGE = `USB device selection was cancelled. Put the Car Thing in maskrom mode. ${RETRY_HINT}`;

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KiB', 'MiB', 'GiB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${value.toFixed(digits)} ${units[unit]}`;
}

export function formatDuration(milliseconds) {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return '';
  const totalSeconds = Math.max(0, Math.round(milliseconds / 1000));
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}m ${seconds}s`;
}

export function formatRate(kibPerSecond) {
  if (!Number.isFinite(kibPerSecond) || kibPerSecond <= 0) return '';
  if (kibPerSecond >= 1024) return `${(kibPerSecond / 1024).toFixed(1)} MiB/s`;
  return `${Math.round(kibPerSecond)} KiB/s`;
}

function collectFileRefs(value, refs = new Set()) {
  if (!value || typeof value !== 'object') return refs;
  if (Array.isArray(value)) {
    for (const item of value) collectFileRefs(item, refs);
    return refs;
  }
  if (typeof value.filePath === 'string') refs.add(normalizeZipPath(value.filePath));
  for (const [key, child] of Object.entries(value)) {
    if (key !== 'filePath' && child && typeof child === 'object') collectFileRefs(child, refs);
  }
  return refs;
}

export function validateMeta(meta, archive) {
  if (!meta || typeof meta !== 'object' || Array.isArray(meta)) {
    throw new Error('meta.json must contain a JSON object.');
  }
  for (const field of ['name', 'version', 'description']) {
    if (typeof meta[field] !== 'string' || meta[field].trim() === '') {
      throw new Error(`meta.json is missing "${field}".`);
    }
  }
  if (!Array.isArray(meta.steps) || meta.steps.length === 0) {
    throw new Error('meta.json has no flash steps.');
  }
  if (!Number.isInteger(meta.metadataVersion) || ![1, 2].includes(meta.metadataVersion)) {
    throw new Error(`Unsupported meta.json version "${meta.metadataVersion}". FlashThing supports versions 1 and 2.`);
  }
  for (const step of meta.steps) {
    if (!step || typeof step !== 'object' || typeof step.type !== 'string') {
      throw new Error('meta.json contains a flash step with no type.');
    }
    if (UNSUPPORTED_STEP_TYPES.has(step.type)) {
      throw new Error(`FlashThing does not support "${step.type}" steps in meta.json.`);
    }
    if (!SUPPORTED_STEP_TYPES.has(step.type)) {
      throw new Error(`meta.json contains an unknown flash step type "${step.type}".`);
    }
    if (step.type === 'wait' && step.value?.type === 'userInput') {
      throw new Error('FlashThing does not support wait steps with userInput in meta.json.');
    }
  }

  const refs = [...collectFileRefs(meta)];
  for (const ref of refs) {
    const entry = archive.get(ref);
    if (!entry) {
      throw new Error(`The ZIP is missing "${ref}", which meta.json needs.`);
    }
    archive.assertReadable(entry);
  }
  return refs;
}

export function describeStep(data) {
  if (!data || typeof data !== 'object') return 'Working…';
  const type = data.type;
  const base = STEP_LABELS[type] || type || 'Working…';
  if (type === 'restorePartition' && data.value?.name) return `${base} ${data.value.name}`;
  if (type === 'writeBootPartition' && data.value?.hwpart != null) {
    const part =
      data.value.hwpart === 1 ? 'boot0' : data.value.hwpart === 2 ? 'boot1' : `hwpart ${data.value.hwpart}`;
    return `${base} ${part}`;
  }
  if (type === 'writeUserArea' && data.value?.lba != null) return `${base} at LBA ${data.value.lba}`;
  if (type === 'log' && typeof data.value === 'string') {
    const message = data.value.trim().replace(/\s+/g, ' ');
    if (!message) return base;
    return `Device: ${message.length > 90 ? `${message.slice(0, 87)}…` : message}`;
  }
  return base;
}

export function formatStepProgress(step, total) {
  return total ? `Step ${Math.min(step, total)} of ${total}` : `Step ${step}`;
}

export function friendlyError(error) {
  const message = error?.message ? String(error.message) : String(error || 'Unknown error.');
  const raw = message.replace(/^JS error:\s*/i, '');
  const lower = raw.toLowerCase();
  if (lower.includes('cancelled') || lower.includes('canceled') || error?.name === 'AbortError') {
    return CANCELLED_MESSAGE;
  }
  if (/could not find device|device not found|notfound/i.test(raw)) {
    return `Car Thing not found. Check the USB cable and put it in maskrom mode: unplug it, hold presets 1 and 4, then plug USB. ${RETRY_HINT}`;
  }
  if (/wrong mode|not in maskrom|amlogic burn mode/i.test(raw)) {
    return `The Car Thing is not in maskrom mode. Unplug it, hold presets 1 and 4 while plugging USB. ${RETRY_HINT}`;
  }
  if (/access denied|permission|not allowed|security/i.test(raw) || error?.name === 'SecurityError') {
    return `The browser could not get USB access. Use desktop Chrome or Edge over HTTPS, close other flasher tabs, check the Windows driver or Linux udev rule, and replug in maskrom mode. ${RETRY_HINT}`;
  }
  if (/claim|interface/i.test(raw)) {
    return `The browser could not claim the Car Thing. Close other tools that use USB and replug it in maskrom mode. ${RETRY_HINT}`;
  }
  if (/disconnected|lost|unavailable|networkerror|transfer|timed out|timeout/i.test(raw)) {
    return `Lost the connection to the Car Thing. Replug it in maskrom mode. ${RETRY_HINT}`;
  }
  return raw || 'Flash failed.';
}
