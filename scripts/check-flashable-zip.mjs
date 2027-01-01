#!/usr/bin/env node
// Validate a FlashThing ZIP and test the optional Muse SDK token staging step.
// Usage: node scripts/check-flashable-zip.mjs <zip> [--info-out <json-file>]

import { createHash } from 'node:crypto';
import { createReadStream, openAsBlob, statSync, writeFileSync } from 'node:fs';
import { basename, resolve } from 'node:path';
import { ZipArchive } from '../docs/flasher/zip-reader.js';
import {
  TOKEN_BLOCK_BYTES,
  TOKEN_FILE_PATH,
  prepareTokenizedFlash,
  validateMeta,
} from '../docs/flasher/flasher-core.js';

const TEST_TOKEN = 'mgst_' + 'A'.repeat(42) + 'A';
const MAX_META_BYTES = 1024 * 1024;

function usage() {
  console.error('Usage: node scripts/check-flashable-zip.mjs <zip> [--info-out <json-file>]');
}

const args = process.argv.slice(2);
let zipPath = '';
let infoOut = '';
for (let index = 0; index < args.length; index += 1) {
  const arg = args[index];
  if (arg === '--info-out') {
    infoOut = args[index + 1] || '';
    if (!infoOut) {
      usage();
      process.exit(2);
    }
    index += 1;
  } else if (arg === '-h' || arg === '--help') {
    usage();
    process.exit(0);
  } else if (!zipPath) {
    zipPath = arg;
  } else {
    usage();
    process.exit(2);
  }
}

if (!zipPath) {
  usage();
  process.exit(2);
}

const absolute = resolve(zipPath);
const zipStat = statSync(absolute);
if (!zipStat.isFile() || zipStat.size === 0) {
  throw new Error(`Not a non-empty ZIP file: ${zipPath}`);
}

const archive = await ZipArchive.fromBlob(await openAsBlob(absolute));
const metaEntry = archive.get('meta.json');
if (!metaEntry) throw new Error('The ZIP has no meta.json at its root.');
if (metaEntry.uncompressedSize > MAX_META_BYTES) {
  throw new Error('meta.json is too large to be a FlashThing image.');
}
const metaBytes = await archive.readAll('meta.json');
const meta = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(metaBytes));
const refs = validateMeta(meta, archive);

const prepared = await prepareTokenizedFlash(meta, archive, TEST_TOKEN);
const provisionedRefs = validateMeta(prepared.meta, {
  get: (path) => (path === TOKEN_FILE_PATH ? { name: TOKEN_FILE_PATH } : archive.get(path)),
  assertReadable: (entry) => {
    if (entry.name !== TOKEN_FILE_PATH) archive.assertReadable(entry);
  },
});
if (prepared.block.length !== TOKEN_BLOCK_BYTES) {
  throw new Error('The token block has an unexpected size.');
}
if (!provisionedRefs.includes(TOKEN_FILE_PATH)) {
  throw new Error('The token step did not add its payload file.');
}

const sha256 = await new Promise((resolveHash, rejectHash) => {
  const hash = createHash('sha256');
  const stream = createReadStream(absolute);
  stream.on('data', (chunk) => hash.update(chunk));
  stream.on('end', () => resolveHash(hash.digest('hex')));
  stream.on('error', rejectHash);
});

const info = {
  asset: basename(absolute),
  name: meta.name,
  version: meta.version,
  description: meta.description,
  size: zipStat.size,
  sha256,
  steps: meta.steps.length,
  payload_files: refs.length,
  token_lba: prepared.tokenLba,
  token_test: 'ok',
};

if (infoOut) writeFileSync(infoOut, `${JSON.stringify(info, null, 2)}\n`, 'utf8');
console.log(
  `Flashable image: ${info.name} ${info.version} (${info.steps} steps, ${info.payload_files} payload files; token block at LBA ${info.token_lba})`,
);
