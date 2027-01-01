import assert from 'node:assert/strict';
import test from 'node:test';
import {
  CANCELLED_MESSAGE,
  describeStep,
  formatBytes,
  formatDuration,
  formatRate,
  formatStepProgress,
  friendlyError,
  validateMeta,
} from '../docs/flasher/flasher-core.js';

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

test('formatters stay readable for progress output', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.00 MiB');
  assert.equal(formatDuration(65000), '1m 5s');
  assert.equal(formatRate(2048), '2.0 MiB/s');
  assert.equal(formatRate(0), '');
});
