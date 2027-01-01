import assert from 'node:assert/strict';
import test from 'node:test';
import { crc32, deflateRawSync } from 'node:zlib';
import { ZipArchive, ZipError } from '../docs/flasher/zip-reader.js';

const encoder = new TextEncoder();

function u16(value) {
  const buffer = Buffer.alloc(2);
  buffer.writeUInt16LE(value);
  return buffer;
}

function u32(value) {
  const buffer = Buffer.alloc(4);
  buffer.writeUInt32LE(value);
  return buffer;
}

function u64(value) {
  const buffer = Buffer.alloc(8);
  buffer.writeBigUInt64LE(BigInt(value));
  return buffer;
}

function zip64Extra(values) {
  const body = Buffer.concat(values.map(u64));
  return Buffer.concat([u16(0x0001), u16(body.length), body]);
}

// Build a small ZIP archive. ZIP64 archives use the 0xffffffff sentinels,
// ZIP64 extra fields, a ZIP64 end record, and a ZIP64 locator.
function makeZip(entries, { zip64 = false } = {}) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  for (const entry of entries) {
    const name = Buffer.from(entry.name, 'utf8');
    const data = Buffer.from(entry.data);
    const method = entry.method ?? 0;
    const compressed = method === 8 ? deflateRawSync(data) : data;
    const checksum = entry.crc ?? (crc32(data) >>> 0);
    const localOffset = offset;

    const localExtra = zip64 ? zip64Extra([data.length, compressed.length]) : Buffer.alloc(0);
    const localHeader = Buffer.concat([
      u32(0x04034b50),
      u16(20),
      u16(0),
      u16(method),
      u16(0),
      u16(0),
      u32(checksum),
      u32(zip64 ? 0xffffffff : compressed.length),
      u32(zip64 ? 0xffffffff : data.length),
      u16(name.length),
      u16(localExtra.length),
      name,
      localExtra,
    ]);
    localParts.push(localHeader, compressed);
    offset += localHeader.length + compressed.length;

    const centralExtra = zip64
      ? zip64Extra([data.length, compressed.length, localOffset])
      : Buffer.alloc(0);
    centralParts.push(
      Buffer.concat([
        u32(0x02014b50),
        u16(45),
        u16(20),
        u16(0),
        u16(method),
        u16(0),
        u16(0),
        u32(checksum),
        u32(zip64 ? 0xffffffff : compressed.length),
        u32(zip64 ? 0xffffffff : data.length),
        u16(name.length),
        u16(centralExtra.length),
        u16(0),
        u16(0),
        u16(0),
        u32(0),
        u32(zip64 ? 0xffffffff : localOffset),
        name,
        centralExtra,
      ]),
    );
  }

  const central = Buffer.concat(centralParts);
  const centralOffset = offset;
  const centralSize = central.length;

  if (zip64) {
    const zip64Offset = centralOffset + centralSize;
    const zip64Record = Buffer.concat([
      u32(0x06064b50),
      u64(44),
      u16(45),
      u16(45),
      u32(0),
      u32(0),
      u64(entries.length),
      u64(entries.length),
      u64(centralSize),
      u64(centralOffset),
    ]);
    const locator = Buffer.concat([u32(0x07064b50), u32(0), u64(zip64Offset), u32(1)]);
    const eocd = Buffer.concat([
      u32(0x06054b50),
      u16(0),
      u16(0),
      u16(0xffff),
      u16(0xffff),
      u32(0xffffffff),
      u32(0xffffffff),
      u16(0),
    ]);
    return new Blob([Buffer.concat([...localParts, central, zip64Record, locator, eocd])]);
  }

  const eocd = Buffer.concat([
    u32(0x06054b50),
    u16(0),
    u16(0),
    u16(entries.length),
    u16(entries.length),
    u32(centralSize),
    u32(centralOffset),
    u16(0),
  ]);
  return new Blob([Buffer.concat([...localParts, central, eocd])]);
}

function sequence(length, seed) {
  const bytes = new Uint8Array(length);
  let state = seed >>> 0;
  for (let index = 0; index < length; index += 1) {
    state = (Math.imul(state, 1103515245) + 12345) >>> 0;
    bytes[index] = (state >>> 16) & 0xff;
  }
  return bytes;
}

async function readChunked(handle, sizes) {
  const chunks = [];
  let remaining = handle.size;
  let index = 0;
  while (remaining > 0) {
    const length = Math.min(sizes[index % sizes.length], remaining);
    const chunk = await handle.read(length);
    assert.ok(chunk instanceof Uint8Array);
    assert.equal(chunk.length, length);
    chunks.push(Buffer.from(chunk));
    remaining -= length;
    index += 1;
  }
  return Buffer.concat(chunks);
}

function matchesZipError(pattern) {
  return (error) => {
    assert.ok(error instanceof ZipError);
    assert.match(error.message, pattern);
    return true;
  };
}

test('stored entries read whole and in arbitrary chunks', async () => {
  const meta = encoder.encode(JSON.stringify({ name: 'Muse Thing dev image', metadataVersion: 2 }));
  const root = sequence(9000, 1);
  const archive = await ZipArchive.fromBlob(
    makeZip([
      { name: 'meta.json', data: meta },
      { name: 'images/root.img', data: root },
    ]),
  );

  assert.equal(archive.get('meta.json').method, 0);
  assert.equal(archive.has('meta.json'), true);
  assert.deepEqual(Buffer.from(await archive.readAll('meta.json')), Buffer.from(meta));

  const handle = await archive.open('./images/root.img');
  assert.equal(handle.size, root.length);
  assert.deepEqual(await readChunked(handle, [1, 17, 4096, 65536, 1000]), Buffer.from(root));
  await assert.rejects(handle.read(1), matchesZipError(/past the end of "images\/root\.img"/));
});

test('deflated entries decompress while streaming', async () => {
  const payload = encoder.encode(
    Array.from(
      { length: 4000 },
      (_, index) => `row ${index}: Muse Thing flash payload ${'abcd'.repeat(8)}\n`,
    ).join(''),
  );
  const archive = await ZipArchive.fromBlob(
    makeZip([{ name: 'payload.bin', method: 8, data: payload }]),
  );

  const entry = archive.get('payload.bin');
  assert.equal(entry.method, 8);
  assert.equal(entry.uncompressedSize, payload.length);
  assert.ok(entry.compressedSize < payload.length);
  assert.deepEqual(Buffer.from(await archive.readAll('payload.bin')), Buffer.from(payload));

  const handle = await archive.open('payload.bin');
  const streamed = await readChunked(handle, [1, 17, 4096, 65536, 131073, 1000]);
  assert.deepEqual(streamed, Buffer.from(payload));
  await assert.rejects(handle.read(1), matchesZipError(/past the end of "payload\.bin"/));
});

test('ZIP64 directory and extra fields resolve entry data', async () => {
  const meta = encoder.encode('{"metadataVersion":2}');
  const payload = encoder.encode('zip64 payload block\n'.repeat(2000));
  const archive = await ZipArchive.fromBlob(
    makeZip(
      [
        { name: 'meta.json', data: meta },
        { name: 'payload.bin', method: 8, data: payload },
      ],
      { zip64: true },
    ),
  );

  assert.equal(archive.entries.size, 2);
  assert.equal(archive.get('meta.json').localHeaderOffset, 0);
  const payloadEntry = archive.get('payload.bin');
  assert.ok(payloadEntry.localHeaderOffset > 0);
  assert.equal(payloadEntry.uncompressedSize, payload.length);
  assert.deepEqual(Buffer.from(await archive.readAll('meta.json')), Buffer.from(meta));
  assert.deepEqual(Buffer.from(await archive.readAll('payload.bin')), Buffer.from(payload));

  const handle = await archive.open('payload.bin');
  assert.deepEqual(await readChunked(handle, [3, 257, 4096, 100000]), Buffer.from(payload));
});

test('missing files fail with a ZipError', async () => {
  const archive = await ZipArchive.fromBlob(
    makeZip([{ name: 'meta.json', data: encoder.encode('{}') }]),
  );

  assert.equal(archive.get('missing.bin'), null);
  assert.equal(archive.has('missing.bin'), false);
  await assert.rejects(
    () => archive.open('missing.bin'),
    matchesZipError(/no file named "missing\.bin"/),
  );
  await assert.rejects(
    () => archive.readAll('missing.bin'),
    matchesZipError(/no file named "missing\.bin"/),
  );
});

test('corrupt entries fail the checksum check', async () => {
  const data = encoder.encode('corrupt payload bytes');
  for (const method of [0, 8]) {
    const archive = await ZipArchive.fromBlob(
      makeZip([{ name: 'payload.bin', method, data, crc: 0xdeadbeef }]),
    );
    const handle = await archive.open('payload.bin');
    const half = Math.floor(data.length / 2);
    assert.deepEqual(Buffer.from(await handle.read(half)), Buffer.from(data.subarray(0, half)));
    await assert.rejects(
      handle.read(handle.size - half),
      matchesZipError(/failed its checksum/),
    );
    await assert.rejects(
      () => archive.readAll('payload.bin'),
      matchesZipError(/failed its checksum/),
    );
  }
});

async function patchCentralEntry(blob, name, fieldOffset, value) {
  const bytes = Buffer.from(await blob.arrayBuffer());
  const eocd = bytes.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  if (eocd < 0) throw new Error('EOCD not found');
  const nameBytes = Buffer.from(name, 'utf8');
  let offset = bytes.readUInt32LE(eocd + 16);
  while (offset + 46 <= bytes.length && bytes.readUInt32LE(offset) === 0x02014b50) {
    const nameLength = bytes.readUInt16LE(offset + 28);
    const extraLength = bytes.readUInt16LE(offset + 30);
    const commentLength = bytes.readUInt16LE(offset + 32);
    if (bytes.subarray(offset + 46, offset + 46 + nameLength).equals(nameBytes)) {
      bytes.writeUInt32LE(value, offset + fieldOffset);
      return new Blob([bytes]);
    }
    offset += 46 + nameLength + extraLength + commentLength;
  }
  throw new Error(`central entry not found: ${name}`);
}

test('stored entries with mismatched sizes are rejected', async () => {
  const data = encoder.encode('mismatch');
  const archive = await ZipArchive.fromBlob(
    await patchCentralEntry(
      makeZip([{ name: 'payload.bin', data }]),
      'payload.bin',
      20,
      data.length - 1,
    ),
  );
  await assert.rejects(
    () => archive.open('payload.bin'),
    matchesZipError(/mismatched sizes/),
  );
});

test('deflated entries that exceed their declared size are rejected', async () => {
  const payload = encoder.encode('deflated payload larger than declared size\n'.repeat(100));
  const archive = await ZipArchive.fromBlob(
    await patchCentralEntry(
      makeZip([{ name: 'payload.bin', method: 8, data: payload }]),
      'payload.bin',
      24,
      payload.length - 5,
    ),
  );
  await assert.rejects(
    () => archive.readAll('payload.bin'),
    matchesZipError(/larger than its declared size/),
  );
});

test('zero-size entries read as empty', async () => {
  for (const method of [0, 8]) {
    const archive = await ZipArchive.fromBlob(
      makeZip([{ name: 'empty.bin', method, data: new Uint8Array(0) }]),
    );
    assert.equal(archive.get('empty.bin').uncompressedSize, 0);
    assert.deepEqual(Buffer.from(await archive.readAll('empty.bin')), Buffer.alloc(0));
  }
});
