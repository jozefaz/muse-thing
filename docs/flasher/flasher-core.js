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
const TOKEN_MAGIC = 'MUSETOK1';
const TOKEN_MAX_BYTES = 1024;
const TOKEN_SECTORS = 8;
const TOKEN_PATTERN = /^mgst_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/;
const MAX_GPT_READ_BYTES = 1024 * 1024;
const utf8Encoder = new TextEncoder();
const asciiDecoder = new TextDecoder('ascii');

export const CANCELLED_MESSAGE = `USB device selection was cancelled. Put the Car Thing in maskrom mode. ${RETRY_HINT}`;
export const TOKEN_FILE_PATH = 'musething-token.bin';
export const TOKEN_BLOCK_BYTES = 4096;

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

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

const SHA256_INIT = new Uint32Array([
  0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
]);

function rotr(value, bits) {
  return (value >>> bits) | (value << (32 - bits));
}

/** Incremental SHA-256 for streaming file checks without loading the file. */
export class Sha256 {
  constructor() {
    this.state = new Uint32Array(SHA256_INIT);
    this.block = new Uint8Array(64);
    this.blockLength = 0;
    this.totalBytes = 0;
  }

  update(data) {
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
    this.totalBytes += bytes.length;
    let offset = 0;
    if (this.blockLength > 0) {
      const take = Math.min(64 - this.blockLength, bytes.length);
      this.block.set(bytes.subarray(0, take), this.blockLength);
      this.blockLength += take;
      offset += take;
      if (this.blockLength === 64) {
        this._compress(this.block, 0);
        this.blockLength = 0;
      }
    }
    while (offset + 64 <= bytes.length) {
      this._compress(bytes, offset);
      offset += 64;
    }
    if (offset < bytes.length) {
      this.block.set(bytes.subarray(offset), 0);
      this.blockLength = bytes.length - offset;
    }
    return this;
  }

  _compress(bytes, offset) {
    const words = new Uint32Array(64);
    for (let index = 0; index < 16; index += 1) {
      const at = offset + index * 4;
      words[index] = ((bytes[at] << 24) | (bytes[at + 1] << 16) | (bytes[at + 2] << 8) | bytes[at + 3]) >>> 0;
    }
    for (let index = 16; index < 64; index += 1) {
      const s0 = rotr(words[index - 15], 7) ^ rotr(words[index - 15], 18) ^ (words[index - 15] >>> 3);
      const s1 = rotr(words[index - 2], 17) ^ rotr(words[index - 2], 19) ^ (words[index - 2] >>> 10);
      words[index] = (words[index - 16] + s0 + words[index - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = this.state;
    for (let index = 0; index < 64; index += 1) {
      const sum1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const choice = (e & f) ^ (~e & g);
      const temp1 = (h + sum1 + choice + SHA256_K[index] + words[index]) >>> 0;
      const sum0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const majority = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (sum0 + majority) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }
    this.state[0] = (this.state[0] + a) >>> 0;
    this.state[1] = (this.state[1] + b) >>> 0;
    this.state[2] = (this.state[2] + c) >>> 0;
    this.state[3] = (this.state[3] + d) >>> 0;
    this.state[4] = (this.state[4] + e) >>> 0;
    this.state[5] = (this.state[5] + f) >>> 0;
    this.state[6] = (this.state[6] + g) >>> 0;
    this.state[7] = (this.state[7] + h) >>> 0;
  }

  digest() {
    const clone = new Sha256();
    clone.state.set(this.state);
    clone.block.set(this.block);
    clone.blockLength = this.blockLength;
    clone.totalBytes = this.totalBytes;
    const bitLength = clone.totalBytes * 8;
    clone.update(new Uint8Array([0x80]));
    if (clone.blockLength > 56) {
      clone.block.fill(0, clone.blockLength);
      clone._compress(clone.block, 0);
      clone.blockLength = 0;
    }
    clone.block.fill(0, clone.blockLength, 56);
    const high = Math.floor(bitLength / 0x100000000) >>> 0;
    const low = bitLength >>> 0;
    clone.block[56] = high >>> 24;
    clone.block[57] = (high >>> 16) & 0xff;
    clone.block[58] = (high >>> 8) & 0xff;
    clone.block[59] = high & 0xff;
    clone.block[60] = low >>> 24;
    clone.block[61] = (low >>> 16) & 0xff;
    clone.block[62] = (low >>> 8) & 0xff;
    clone.block[63] = low & 0xff;
    clone._compress(clone.block, 0);
    const output = new Uint8Array(32);
    for (let index = 0; index < 8; index += 1) {
      output[index * 4] = clone.state[index] >>> 24;
      output[index * 4 + 1] = (clone.state[index] >>> 16) & 0xff;
      output[index * 4 + 2] = (clone.state[index] >>> 8) & 0xff;
      output[index * 4 + 3] = clone.state[index] & 0xff;
    }
    return output;
  }

  hex() {
    return [...this.digest()].map((byte) => byte.toString(16).padStart(2, '0')).join('');
  }
}

export function sha256Hex(data) {
  return new Sha256().update(data).hex();
}

export function parseExpectedSha256(raw) {
  const line = String(raw ?? '').trim();
  if (!line) return null;
  const match = /^([0-9a-fA-F]{64})(?:[ \t]+\*?[^\r\n]+)?$/.exec(line);
  if (!match) {
    throw new Error('Enter a 64-character SHA-256 checksum, or paste a line from the .sha256 file.');
  }
  return match[1].toLowerCase();
}

export function compareSha256(expectedRaw, actual) {
  const expected = parseExpectedSha256(expectedRaw);
  const value = String(actual ?? '').trim().toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(value)) throw new Error('The file checksum is not available yet.');
  if (expected === null) return 'unchecked';
  return expected === value ? 'match' : 'mismatch';
}

function httpsUrl(value, field) {
  let url;
  try {
    url = new URL(String(value ?? ''));
  } catch {
    throw new Error(`Release manifest has an invalid ${field}.`);
  }
  if (url.protocol !== 'https:' || !url.hostname) {
    throw new Error(`Release manifest ${field} must use https.`);
  }
  return url.href;
}

export function parseReleaseManifest(raw) {
  let data = raw;
  if (typeof raw === 'string') {
    try {
      data = JSON.parse(raw);
    } catch {
      throw new Error('The release manifest is not valid JSON.');
    }
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error('The release manifest must be a JSON object.');
  }
  if (data.schema !== 1) throw new Error('The release manifest has an unsupported schema.');
  if (!['dev', 'prod'].includes(data.image)) {
    throw new Error('The release manifest has an invalid image type.');
  }
  for (const field of ['name', 'version', 'description', 'tag', 'commit', 'asset', 'builtAt', 'workflowRunUrl']) {
    if (typeof data[field] !== 'string' || data[field].trim() === '') {
      throw new Error(`Release manifest is missing "${field}".`);
    }
  }
  if (!/^[0-9a-f]{40}$/i.test(data.commit)) {
    throw new Error('Release manifest has an invalid commit.');
  }
  if (!/^[0-9a-f]{64}$/i.test(data.sha256)) {
    throw new Error('Release manifest has an invalid SHA-256 checksum.');
  }
  if (!Number.isSafeInteger(data.size) || data.size <= 0) {
    throw new Error('Release manifest has an invalid file size.');
  }
  if (typeof data.hardwareVerified !== 'boolean') {
    throw new Error('Release manifest is missing a hardware verification flag.');
  }
  let evidenceUrl = null;
  if (typeof data.hardwareEvidenceUrl === 'string' && data.hardwareEvidenceUrl.trim() !== '') {
    evidenceUrl = httpsUrl(data.hardwareEvidenceUrl, 'hardware evidence URL');
  }
  if (data.hardwareVerified && !evidenceUrl) {
    throw new Error('A hardware-verified release needs an evidence URL.');
  }
  return {
    schema: 1,
    image: data.image,
    name: data.name.trim(),
    version: data.version.trim(),
    description: data.description.trim(),
    tag: data.tag.trim(),
    commit: data.commit.toLowerCase(),
    asset: data.asset.trim(),
    assetUrl: httpsUrl(data.assetUrl, 'download URL'),
    releaseUrl: httpsUrl(data.releaseUrl, 'release URL'),
    size: data.size,
    sha256: data.sha256.toLowerCase(),
    builtAt: data.builtAt.trim(),
    workflowRunUrl: httpsUrl(data.workflowRunUrl, 'workflow run URL'),
    releaseSet: typeof data.releaseSet === 'string' ? data.releaseSet.trim() : '',
    provenance: typeof data.provenance === 'string' ? data.provenance.trim() : '',
    hardwareVerified: data.hardwareVerified,
    hardwareEvidenceUrl: evidenceUrl,
  };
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

export function validateToken(raw) {
  const token = String(raw ?? '').trim();
  if (!TOKEN_PATTERN.test(token)) {
    throw new Error('That does not look like a Muse SDK token. It starts with mgst_ and has 48 characters.');
  }
  return token;
}

function fnv1a(bytes) {
  let value = 0x811c9dc5;
  for (let index = 0; index < bytes.length; index += 1) {
    value ^= bytes[index];
    value = Math.imul(value, 0x01000193) >>> 0;
  }
  return value >>> 0;
}

export function buildTokenBlock(raw) {
  const token = validateToken(raw);
  const payload = utf8Encoder.encode(token);
  if (payload.length > TOKEN_MAX_BYTES) throw new Error('The Muse SDK token is too long for the flash stage.');
  const block = new Uint8Array(TOKEN_BLOCK_BYTES);
  block.set(utf8Encoder.encode(TOKEN_MAGIC), 0);
  const view = new DataView(block.buffer);
  view.setUint32(8, payload.length, true);
  view.setUint32(12, fnv1a(payload), true);
  block.set(payload, 16);
  return block;
}

function readU64(view, offset) {
  if (offset + 8 > view.byteLength) throw new Error('The GPT partition table is cut short.');
  const value = view.getBigUint64(offset, true);
  if (value > BigInt(Number.MAX_SAFE_INTEGER)) throw new Error('The GPT partition table has an unsupported value.');
  return Number(value);
}

export function parseGptPartitions(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.byteLength < 1024) {
    throw new Error('The WIC image is too small to contain a GPT partition table.');
  }
  if (asciiDecoder.decode(bytes.subarray(512, 520)) !== 'EFI PART') {
    throw new Error('The WIC image has no GPT partition table.');
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const headerSize = view.getUint32(512 + 12, true);
  if (headerSize < 92 || 512 + headerSize > bytes.byteLength) {
    throw new Error('The GPT header is invalid.');
  }
  const firstUsableLba = readU64(view, 512 + 40);
  const lastUsableLba = readU64(view, 512 + 48);
  const entriesLba = readU64(view, 512 + 72);
  const entryCount = view.getUint32(512 + 80, true);
  const entrySize = view.getUint32(512 + 84, true);
  if (entryCount < 1 || entryCount > 4096 || entrySize < 128 || entrySize > 4096) {
    throw new Error('The GPT partition table has invalid dimensions.');
  }
  const entriesStart = entriesLba * 512;
  const entriesEnd = entriesStart + entryCount * entrySize;
  if (!Number.isSafeInteger(entriesStart) || entriesEnd > bytes.byteLength) {
    throw new Error('The GPT partition table is larger than the supported 1 MiB header window.');
  }
  const partitions = [];
  for (let index = 0; index < entryCount; index += 1) {
    const entryOffset = entriesStart + index * entrySize;
    let empty = true;
    for (let byte = 0; byte < 16; byte += 1) {
      if (bytes[entryOffset + byte] !== 0) {
        empty = false;
        break;
      }
    }
    if (empty) continue;
    let name = '';
    for (let char = 0; char < 36; char += 1) {
      const code = view.getUint16(entryOffset + 56 + char * 2, true);
      if (code === 0) break;
      name += String.fromCharCode(code);
    }
    const firstLba = readU64(view, entryOffset + 32);
    const lastLba = readU64(view, entryOffset + 40);
    if (firstLba < firstUsableLba || lastLba < firstLba || lastLba > lastUsableLba) {
      throw new Error('The GPT partition table has invalid partition bounds.');
    }
    partitions.push({ name, firstLba, lastLba });
  }
  return partitions;
}

export function findGptPartition(partitions, name) {
  return partitions.find((partition) => partition.name === name) || null;
}

export async function readGptPartitions(archive, wicPath) {
  const handle = await archive.open(wicPath);
  const length = Math.min(handle.size, MAX_GPT_READ_BYTES);
  if (length < 1024) throw new Error('The WIC image is too small to contain a GPT partition table.');
  const bytes = new Uint8Array(length);
  let offset = 0;
  while (offset < length) {
    const chunk = await handle.read(length - offset);
    if (!chunk || chunk.length === 0) break;
    const take = Math.min(chunk.length, length - offset);
    bytes.set(chunk.subarray(0, take), offset);
    offset += take;
  }
  if (offset < 1024) throw new Error('The WIC image is too small to contain a GPT partition table.');
  return parseGptPartitions(bytes.subarray(0, offset));
}

export function tokenLbaForPartition(partition) {
  // The BSP env partition is an 8 MiB VFAT image whose uboot.env file sits at
  // the start; the last 4 KiB is free-cluster tail space.  Verify this contract
  // on the first real image flash.
  const lba = partition.lastLba + 1 - TOKEN_SECTORS;
  if (!Number.isSafeInteger(lba) || lba < partition.firstLba) {
    throw new Error('The env partition is too small for the Muse SDK token block.');
  }
  return lba;
}

export function findWicImagePath(meta) {
  if (!meta || !Array.isArray(meta.steps)) return null;
  for (const step of meta.steps) {
    if (step?.type !== 'writeUserArea') continue;
    const value = step.value;
    if (!value || Number(value.lba) !== 0 || typeof value.data?.filePath !== 'string') continue;
    return normalizeZipPath(value.data.filePath);
  }
  return null;
}

export function buildProvisionedMeta(meta, tokenLba) {
  if (!meta || meta.metadataVersion !== 2) {
    throw new Error('Muse SDK token inclusion needs a metadataVersion 2 WIC image.');
  }
  if (!findWicImagePath(meta)) {
    throw new Error('This ZIP has no WIC disk image for the Muse SDK token.');
  }
  if (!Number.isSafeInteger(tokenLba) || tokenLba < 0) {
    throw new Error('The Muse SDK token block has an invalid disk location.');
  }
  const steps = [
    ...meta.steps,
    { type: 'writeUserArea', value: { lba: tokenLba, data: { filePath: TOKEN_FILE_PATH } } },
  ];
  const next = { ...meta, steps };
  return { meta: next, metaText: JSON.stringify(next, null, 2) };
}

export async function prepareTokenizedFlash(meta, archive, rawToken) {
  const token = validateToken(rawToken);
  if (!meta || meta.metadataVersion !== 2) {
    throw new Error('Muse SDK token inclusion needs a metadataVersion 2 WIC image.');
  }
  const wicPath = findWicImagePath(meta);
  if (!wicPath) throw new Error('This ZIP has no WIC disk image for the Muse SDK token.');
  const partitions = await readGptPartitions(archive, wicPath);
  const env = findGptPartition(partitions, 'env');
  if (!env) throw new Error('This WIC image has no env partition for the Muse SDK token.');
  const tokenLba = tokenLbaForPartition(env);
  const { meta: nextMeta, metaText } = buildProvisionedMeta(meta, tokenLba);
  return { token, tokenLba, meta: nextMeta, metaText, block: buildTokenBlock(token) };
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
  if (type === 'writeUserArea' && data.value?.data?.filePath === TOKEN_FILE_PATH) return 'Writing Muse SDK token';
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
