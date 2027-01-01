import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import {
  CANCELLED_MESSAGE,
  Sha256,
  TOKEN_BLOCK_BYTES,
  TOKEN_FILE_PATH,
  buildProvisionedMeta,
  buildTokenBlock,
  compareSha256,
  describeStep,
  findGptPartition,
  findWicImagePath,
  formatBytes,
  formatDuration,
  formatRate,
  formatStepProgress,
  friendlyError,
  parseExpectedSha256,
  parseGptPartitions,
  parseReleaseManifest,
  prepareTokenizedFlash,
  sha256Hex,
  tokenLbaForPartition,
  validateMeta,
  validateToken,
} from '../docs/flasher/flasher-core.js';

const TOKEN = 'mgst_' + 'A'.repeat(42) + 'A';

function fakeArchive(paths = []) {
  const readable = new Set(paths);
  return {
    get(path) {
      return readable.has(path) ? { name: path } : null;
    },
    assertReadable() {},
  };
}

function baseMeta(steps) {
  return {
    name: 'Muse Thing dev image',
    version: '1.0.0',
    description: 'Test image',
    metadataVersion: 2,
    steps,
  };
}

test('validateMeta accepts supported steps and returns normalized file references', () => {
  const meta = baseMeta([
    { type: 'writeBootPartition', value: { hwpart: 1, data: { filePath: './images/root.img' } } },
  ]);
  const refs = validateMeta(meta, fakeArchive(['meta.json', 'images/root.img']));
  assert.deepEqual(refs, ['images/root.img']);
});

test('validateMeta rejects unsupported, unknown, and user-input wait steps', () => {
  const archive = fakeArchive(['meta.json']);
  assert.throws(
    () => validateMeta(baseMeta([{ type: 'identify' }]), archive),
    /does not support "identify" steps/,
  );
  assert.throws(
    () => validateMeta(baseMeta([{ type: 'wait', value: { type: 'userInput', message: 'Continue' } }]), archive),
    /does not support wait steps with userInput/,
  );
  assert.throws(
    () => validateMeta(baseMeta([{ type: 'formatDisk' }]), archive),
    /unknown flash step type "formatDisk"/,
  );
});

test('validateMeta rejects bad metadata and missing payload files', () => {
  const archive = fakeArchive(['meta.json']);
  assert.throws(() => validateMeta(baseMeta([]), archive), /no flash steps/);
  assert.throws(
    () => validateMeta({ ...baseMeta([{ type: 'log', value: 'x' }]), metadataVersion: 3 }, archive),
    /Unsupported meta\.json version/,
  );
  const meta = baseMeta([
    { type: 'writeUserArea', value: { lba: 0, data: { filePath: 'images/missing.img' } } },
  ]);
  assert.throws(
    () => validateMeta(meta, archive),
    /The ZIP is missing "images\/missing\.img"/,
  );
});

test('formatStepProgress shows 1-based FlashThing step numbers', () => {
  assert.equal(formatStepProgress(0, 3), 'Step 0 of 3');
  assert.equal(formatStepProgress(1, 3), 'Step 1 of 3');
  assert.equal(formatStepProgress(3, 3), 'Step 3 of 3');
  assert.equal(formatStepProgress(9, 3), 'Step 3 of 3');
  assert.equal(formatStepProgress(2, 0), 'Step 2');
});

test('describeStep names partitions, user-area writes, and log lines', () => {
  assert.equal(
    describeStep({ type: 'writeBootPartition', value: { hwpart: 1 } }),
    'Writing boot partition boot0',
  );
  assert.equal(describeStep({ type: 'writeUserArea', value: { lba: 0 } }), 'Writing disk image at LBA 0');
  assert.equal(
    describeStep({ type: 'writeUserArea', value: { lba: 20472, data: { filePath: TOKEN_FILE_PATH } } }),
    'Writing Muse SDK token',
  );
  assert.equal(describeStep({ type: 'restorePartition', value: { name: 'bootfs' } }), 'Writing partition bootfs');
  assert.equal(describeStep({ type: 'log', value: '  hello\n  world  ' }), 'Device: hello world');
  assert.equal(describeStep({ type: 'unknown' }), 'unknown');
});

test('friendlyError maps common failures to retry guidance', () => {
  assert.equal(friendlyError(new Error('USB device selection was cancelled.')), CANCELLED_MESSAGE);
  assert.match(
    friendlyError(new Error('JS error: device not found!')),
    /Car Thing not found.*Try again.*Flash Car Thing/,
  );
  assert.match(friendlyError(new Error('device in wrong mode!')), /not in maskrom mode.*Try again/);
  assert.match(friendlyError(new Error('Access denied')), /could not get USB access.*Windows driver/);
  assert.match(friendlyError(new Error('Could not claim interface')), /could not claim the Car Thing/);
  assert.match(friendlyError(new Error('operation timed out')), /Lost the connection/);
  assert.equal(friendlyError(new Error('plain failure')), 'plain failure');
});

function makeGpt(partitions) {
  const entryCount = Math.max(1, partitions.length);
  const bytes = new Uint8Array(1024 + entryCount * 128);
  const view = new DataView(bytes.buffer);
  bytes.set(new TextEncoder().encode('EFI PART'), 512);
  view.setUint32(512 + 12, 92, true);
  view.setBigUint64(512 + 40, 34n, true);
  view.setBigUint64(512 + 48, 100000n, true);
  view.setBigUint64(512 + 72, 2n, true);
  view.setUint32(512 + 80, entryCount, true);
  view.setUint32(512 + 84, 128, true);
  partitions.forEach((partition, index) => {
    const offset = 1024 + index * 128;
    bytes[offset] = 1;
    view.setBigUint64(offset + 32, BigInt(partition.firstLba), true);
    view.setBigUint64(offset + 40, BigInt(partition.lastLba), true);
    const name = new TextEncoder().encode(partition.name);
    for (let char = 0; char < name.length; char += 1) {
      view.setUint16(offset + 56 + char * 2, name[char], true);
    }
  });
  return bytes;
}

function wicMeta() {
  return baseMeta([
    { type: 'writeUserArea', value: { lba: 0, data: { filePath: './superbird.wic' }, sparse: true } },
  ]);
}

test('validateToken trims valid tokens and rejects bad input', () => {
  assert.equal(validateToken(`  ${TOKEN}\n`), TOKEN);
  for (const bad of ['', 'mgst_short', `${TOKEN}A`, TOKEN.replace('mgst_', 'xxxx_')]) {
    assert.throws(() => validateToken(bad), /does not look like a Muse SDK token/);
  }
});

test('buildTokenBlock locks the header, checksum, padding, and size', () => {
  const block = buildTokenBlock(TOKEN);
  assert.equal(block.length, TOKEN_BLOCK_BYTES);
  assert.equal(new TextDecoder().decode(block.subarray(0, 8)), 'MUSETOK1');
  const view = new DataView(block.buffer);
  assert.equal(view.getUint32(8, true), 48);
  assert.equal(view.getUint32(12, true), 0xf1fd6ce8);
  assert.equal(new TextDecoder().decode(block.subarray(16, 64)), TOKEN);
  assert.ok(block.subarray(64).every((byte) => byte === 0));
});

test('parseGptPartitions finds env and computes the token staging LBA', () => {
  const parts = parseGptPartitions(
    makeGpt([
      { name: 'env', firstLba: 4096, lastLba: 20479 },
      { name: 'root_a', firstLba: 30000, lastLba: 40000 },
    ]),
  );
  assert.deepEqual(parts[0], { name: 'env', firstLba: 4096, lastLba: 20479 });
  assert.equal(parts[1].name, 'root_a');
  const env = findGptPartition(parts, 'env');
  assert.equal(tokenLbaForPartition(env), 20472);
  assert.equal(findGptPartition(parts, 'missing'), null);
  assert.throws(() => parseGptPartitions(new Uint8Array(2048)), /no GPT partition table/);
  assert.throws(
    () => parseGptPartitions(makeGpt([{ name: 'env', firstLba: 4096, lastLba: 200000 }])),
    /invalid partition bounds/,
  );
  assert.throws(() => tokenLbaForPartition({ firstLba: 4096, lastLba: 4098 }), /too small/);
});

test('prepareTokenizedFlash adds a token write step without changing the original meta', async () => {
  const meta = wicMeta();
  assert.equal(findWicImagePath(meta), 'superbird.wic');
  const gpt = makeGpt([{ name: 'env', firstLba: 4096, lastLba: 20479 }]);
  const archive = {
    async open(path) {
      assert.equal(path, 'superbird.wic');
      let offset = 0;
      return {
        size: gpt.length,
        async read(length) {
          const chunk = gpt.slice(offset, offset + length);
          offset += chunk.length;
          return chunk;
        },
      };
    },
  };
  const prepared = await prepareTokenizedFlash(meta, archive, ` ${TOKEN} `);
  assert.equal(prepared.token, TOKEN);
  assert.equal(prepared.tokenLba, 20472);
  assert.equal(prepared.block.length, TOKEN_BLOCK_BYTES);
  assert.equal(meta.steps.length, 1);
  const last = prepared.meta.steps.at(-1);
  assert.deepEqual(last, {
    type: 'writeUserArea',
    value: { lba: 20472, data: { filePath: TOKEN_FILE_PATH } },
  });
  assert.equal(JSON.parse(prepared.metaText).steps.length, 2);
});

test('token inclusion rejects old or non-WIC metadata', () => {
  assert.throws(
    () => buildProvisionedMeta({ ...baseMeta([{ type: 'log', value: 'x' }]), metadataVersion: 1 }, 10),
    /metadataVersion 2/,
  );
  assert.throws(() => buildProvisionedMeta(baseMeta([{ type: 'log', value: 'x' }]), 10), /no WIC/);
});

test('formatters stay readable for progress output', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.00 MiB');
  assert.equal(formatDuration(65000), '1m 5s');
  assert.equal(formatRate(2048), '2.0 MiB/s');
  assert.equal(formatRate(0), '');
});

test('streaming SHA-256 matches Node crypto across chunk sizes', () => {
  const vectors = [
    new Uint8Array(0),
    new TextEncoder().encode('abc'),
    new TextEncoder().encode('a'.repeat(1000)),
    new Uint8Array(4096 + 13).map((_, index) => index % 251),
  ];
  for (const bytes of vectors) {
    const expected = createHash('sha256').update(bytes).digest('hex');
    assert.equal(sha256Hex(bytes), expected);
    const hash = new Sha256();
    let offset = 0;
    for (const size of [1, 63, 64, 65, 7, 128, 3]) {
      if (offset >= bytes.length) break;
      const end = Math.min(bytes.length, offset + size);
      hash.update(bytes.subarray(offset, end));
      offset = end;
    }
    if (offset < bytes.length) hash.update(bytes.subarray(offset));
    assert.equal(hash.hex(), expected);
    assert.equal(hash.hex(), expected);
  }
});

test('parseExpectedSha256 accepts bare digests and sha256sum lines', () => {
  const digest = 'A'.repeat(64);
  assert.equal(parseExpectedSha256(''), null);
  assert.equal(parseExpectedSha256('   '), null);
  assert.equal(parseExpectedSha256(digest), 'a'.repeat(64));
  assert.equal(parseExpectedSha256(`${digest}  musething-dev-image.zip\n`), 'a'.repeat(64));
  assert.equal(parseExpectedSha256(`${digest} *musething-dev-image.zip`), 'a'.repeat(64));
  for (const bad of ['abc', 'z'.repeat(64), `${digest}\nsecond`]) {
    assert.throws(() => parseExpectedSha256(bad), /64-character SHA-256/);
  }
});

test('compareSha256 reports unchecked, match, and mismatch', () => {
  const actual = 'b'.repeat(64);
  assert.equal(compareSha256('', actual), 'unchecked');
  assert.equal(compareSha256('B'.repeat(64), actual), 'match');
  assert.equal(compareSha256('c'.repeat(64), actual), 'mismatch');
  assert.throws(() => compareSha256('b'.repeat(64), 'not-a-hash'), /not available yet/);
});

function releaseManifest(overrides = {}) {
  return {
    schema: 1,
    image: 'dev',
    name: 'Muse Thing dev image',
    version: '1.0',
    description: 'Test image',
    tag: 'dev-image-2027-01-15',
    commit: 'A'.repeat(40),
    asset: 'musething-dev-image-superbird-flashthing.zip',
    assetUrl: 'https://github.com/example/muse-thing/releases/download/dev-image-2027-01-15/musething-dev-image-superbird-flashthing.zip',
    releaseUrl: 'https://github.com/example/muse-thing/releases/tag/dev-image-2027-01-15',
    size: 123456,
    sha256: 'B'.repeat(64),
    builtAt: '2027-01-15T00:00:00Z',
    workflowRunUrl: 'https://github.com/example/muse-thing/actions/runs/1',
    releaseSet: 'dev',
    provenance: 'github-attestation',
    hardwareVerified: false,
    hardwareEvidenceUrl: null,
    ...overrides,
  };
}

test('parseReleaseManifest normalizes release facts and requires HTTPS URLs', () => {
  const manifest = parseReleaseManifest(JSON.stringify(releaseManifest()));
  assert.equal(manifest.image, 'dev');
  assert.equal(manifest.commit, 'a'.repeat(40));
  assert.equal(manifest.sha256, 'b'.repeat(64));
  assert.equal(manifest.hardwareVerified, false);
  assert.equal(manifest.hardwareEvidenceUrl, null);
  assert.equal(manifest.provenance, 'github-attestation');

  const verified = parseReleaseManifest(
    releaseManifest({
      hardwareVerified: true,
      hardwareEvidenceUrl: 'https://github.com/example/muse-thing/blob/main/docs/hardware-validation-runbook.md',
    }),
  );
  assert.equal(verified.hardwareVerified, true);
  assert.match(verified.hardwareEvidenceUrl, /^https:\/\/github\.com\//);

  assert.throws(() => parseReleaseManifest('not json'), /not valid JSON/);
  assert.throws(() => parseReleaseManifest(releaseManifest({ schema: 2 })), /unsupported schema/);
  assert.throws(() => parseReleaseManifest(releaseManifest({ commit: 'short' })), /invalid commit/);
  assert.throws(() => parseReleaseManifest(releaseManifest({ sha256: 'short' })), /invalid SHA-256/);
  assert.throws(() => parseReleaseManifest(releaseManifest({ size: 0 })), /invalid file size/);
  assert.throws(
    () => parseReleaseManifest(releaseManifest({ assetUrl: 'http://github.com/file.zip' })),
    /download URL must use https/,
  );
  assert.throws(
    () => parseReleaseManifest(releaseManifest({ releaseUrl: 'javascript:alert(1)' })),
    /release URL must use https/,
  );
  assert.throws(
    () => parseReleaseManifest(releaseManifest({ hardwareVerified: true, hardwareEvidenceUrl: null })),
    /needs an evidence URL/,
  );
});
