// Minimal streaming ZIP reader for FlashThing image archives.
// Reads the central directory once, then serves stored or deflated entries
// directly from the selected File slice without loading the whole image into memory.

const EOCD_SIGNATURE = 0x06054b50;
const ZIP64_LOCATOR_SIGNATURE = 0x07064b50;
const ZIP64_EOCD_SIGNATURE = 0x06064b50;
const CENTRAL_HEADER_SIGNATURE = 0x02014b50;
const LOCAL_HEADER_SIGNATURE = 0x04034b50;
const MAX_EOCD_SEARCH = 22 + 0xffff;
const MAX_SAFE = Number.MAX_SAFE_INTEGER;
const utf8Decoder = new TextDecoder('utf-8');

export class ZipError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ZipError';
  }
}

const CRC_TABLE = new Uint32Array(256);
for (let index = 0; index < 256; index += 1) {
  let value = index;
  for (let bit = 0; bit < 8; bit += 1) {
    value = (value & 1) !== 0 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  }
  CRC_TABLE[index] = value >>> 0;
}

function updateCrc(crc, bytes) {
  let value = crc;
  for (let index = 0; index < bytes.length; index += 1) {
    value = CRC_TABLE[(value ^ bytes[index]) & 0xff] ^ (value >>> 8);
  }
  return value >>> 0;
}

function assertChecksum(entry, crc) {
  const actual = (crc ^ 0xffffffff) >>> 0;
  if (actual !== entry.crc32) {
    throw new ZipError(`ZIP entry "${entry.name}" failed its checksum.`);
  }
}

export function normalizeZipPath(path) {
  if (typeof path !== 'string') throw new ZipError('Flash image contains an invalid file path.');
  let value = path.replace(/\\/g, '/');
  while (value.startsWith('./')) value = value.slice(2);
  value = value.replace(/^\/+/, '');
  const parts = [];
  for (const part of value.split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') {
      if (parts.length === 0) throw new ZipError(`Flash image path "${path}" leaves the archive root.`);
      parts.pop();
    } else {
      parts.push(part);
    }
  }
  return parts.join('/');
}

function viewOf(bytes) {
  return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
}

function readU64(view, offset, label) {
  if (offset + 8 > view.byteLength) throw new ZipError('ZIP archive is cut short.');
  const value = view.getBigUint64(offset, true);
  if (value > BigInt(MAX_SAFE)) throw new ZipError(`${label} is too large for this browser.`);
  return Number(value);
}

function parseZip64Extra(extra, entry) {
  const view = viewOf(extra);
  let offset = 0;
  while (offset + 4 <= extra.length) {
    const headerId = view.getUint16(offset, true);
    const size = view.getUint16(offset + 2, true);
    const start = offset + 4;
    const end = start + size;
    if (end > extra.length) throw new ZipError('ZIP extra field is damaged.');
    if (headerId === 0x0001) {
      let cursor = start;
      const take = (label) => {
        if (cursor + 8 > end) throw new ZipError('ZIP64 extra field is damaged.');
        const bytes = viewOf(extra);
        const value = readU64(bytes, cursor, label);
        cursor += 8;
        return value;
      };
      if (entry.uncompressedSize === 0xffffffff) entry.uncompressedSize = take('Uncompressed size');
      if (entry.compressedSize === 0xffffffff) entry.compressedSize = take('Compressed size');
      if (entry.localHeaderOffset === 0xffffffff) entry.localHeaderOffset = take('Local header offset');
      return;
    }
    offset = end;
  }
}

export class ZipArchive {
  constructor(blob) {
    this.blob = blob;
    this.size = blob.size;
    this.entries = new Map();
  }

  static async fromBlob(blob) {
    if (!blob || typeof blob.slice !== 'function' || typeof blob.size !== 'number') {
      throw new ZipError('Select a ZIP file.');
    }
    const archive = new ZipArchive(blob);
    await archive.load();
    return archive;
  }

  async load() {
    if (this.size < 22) throw new ZipError('This file is too small to be a ZIP archive.');

    const tailLength = Math.min(this.size, MAX_EOCD_SEARCH);
    const tail = new Uint8Array(await this.blob.slice(this.size - tailLength, this.size).arrayBuffer());
    const tailView = viewOf(tail);
    let eocd = -1;
    for (let index = tail.length - 22; index >= 0; index -= 1) {
      if (tailView.getUint32(index, true) === EOCD_SIGNATURE) {
        const commentLength = tailView.getUint16(index + 20, true);
        if (index + 22 + commentLength === tail.length) {
          eocd = index;
          break;
        }
      }
    }
    if (eocd < 0) {
      for (let index = tail.length - 22; index >= 0; index -= 1) {
        if (tailView.getUint32(index, true) === EOCD_SIGNATURE) {
          eocd = index;
          break;
        }
      }
    }
    if (eocd < 0) throw new ZipError('This file is not a valid ZIP archive.');

    const eocdOffset = this.size - tail.length + eocd;
    const diskNumber = tailView.getUint16(eocd + 4, true);
    const centralDisk = tailView.getUint16(eocd + 6, true);
    if (diskNumber !== 0 || centralDisk !== 0) {
      throw new ZipError('Multi-part ZIP archives are not supported.');
    }

    let totalEntries = tailView.getUint16(eocd + 10, true);
    let centralSize = tailView.getUint32(eocd + 12, true);
    let centralOffset = tailView.getUint32(eocd + 16, true);

    if (totalEntries === 0xffff || centralSize === 0xffffffff || centralOffset === 0xffffffff) {
      const locatorOffset = eocdOffset - 20;
      if (locatorOffset < 0) throw new ZipError('ZIP64 locator is missing.');
      const locator = new Uint8Array(await this.blob.slice(locatorOffset, locatorOffset + 20).arrayBuffer());
      const locatorView = viewOf(locator);
      if (locatorView.getUint32(0, true) !== ZIP64_LOCATOR_SIGNATURE) {
        throw new ZipError('ZIP64 locator is damaged.');
      }
      const zip64Offset = readU64(locatorView, 8, 'ZIP archive');
      if (zip64Offset + 56 > this.size) throw new ZipError('ZIP64 directory is damaged.');
      const record = new Uint8Array(await this.blob.slice(zip64Offset, zip64Offset + 56).arrayBuffer());
      const recordView = viewOf(record);
      if (recordView.getUint32(0, true) !== ZIP64_EOCD_SIGNATURE) {
        throw new ZipError('ZIP64 directory is damaged.');
      }
      totalEntries = readU64(recordView, 32, 'ZIP entry count');
      centralSize = readU64(recordView, 40, 'ZIP directory size');
      centralOffset = readU64(recordView, 48, 'ZIP directory offset');
    }

    if (centralOffset + centralSize > this.size) throw new ZipError('ZIP archive is cut short.');
    const central = new Uint8Array(await this.blob.slice(centralOffset, centralOffset + centralSize).arrayBuffer());
    if (central.length !== centralSize) throw new ZipError('ZIP archive is cut short.');
    const centralView = viewOf(central);
    let offset = 0;

    for (let count = 0; count < totalEntries; count += 1) {
      if (offset + 46 > central.length || centralView.getUint32(offset, true) !== CENTRAL_HEADER_SIGNATURE) {
        throw new ZipError('ZIP central directory is damaged.');
      }
      const flags = centralView.getUint16(offset + 8, true);
      const method = centralView.getUint16(offset + 10, true);
      const compressedSize = centralView.getUint32(offset + 20, true);
      const uncompressedSize = centralView.getUint32(offset + 24, true);
      const nameLength = centralView.getUint16(offset + 28, true);
      const extraLength = centralView.getUint16(offset + 30, true);
      const commentLength = centralView.getUint16(offset + 32, true);
      const localHeaderOffset = centralView.getUint32(offset + 42, true);
      const nameStart = offset + 46;
      const extraStart = nameStart + nameLength;
      const nextOffset = extraStart + extraLength + commentLength;
      if (nextOffset > central.length) throw new ZipError('ZIP central directory is damaged.');

      const rawName = utf8Decoder.decode(central.subarray(nameStart, extraStart));
      const entry = {
        name: rawName,
        method,
        flags,
        encrypted: (flags & 0x0001) !== 0,
        crc32: centralView.getUint32(offset + 16, true),
        compressedSize,
        uncompressedSize,
        localHeaderOffset,
        dataOffset: null,
      };
      if (compressedSize === 0xffffffff || uncompressedSize === 0xffffffff || localHeaderOffset === 0xffffffff) {
        parseZip64Extra(central.subarray(extraStart, extraStart + extraLength), entry);
      }

      const normalized = normalizeZipPath(rawName);
      const isDirectory = rawName.endsWith('/') || normalized === '';
      if (!isDirectory) this.entries.set(normalized, entry);
      offset = nextOffset;
    }
  }

  get(path) {
    let normalized;
    try {
      normalized = normalizeZipPath(path);
    } catch {
      return null;
    }
    return this.entries.get(normalized) || null;
  }

  has(path) {
    return this.get(path) !== null;
  }

  assertReadable(entry) {
    if (entry.encrypted) {
      throw new ZipError(`ZIP entry "${entry.name}" is encrypted and cannot be flashed.`);
    }
    if (entry.method === 8 && typeof DecompressionStream === 'undefined') {
      throw new ZipError('This browser cannot decompress deflated ZIP entries. Use a current desktop Chrome or Edge.');
    }
    if (entry.method !== 0 && entry.method !== 8) {
      throw new ZipError(
        `ZIP entry "${entry.name}" uses unsupported compression method ${entry.method}. Use a standard deflated or stored ZIP.`,
      );
    }
    if (entry.method === 0 && entry.compressedSize !== entry.uncompressedSize) {
      throw new ZipError(`ZIP entry "${entry.name}" has mismatched sizes.`);
    }
  }

  async dataOffsetOf(entry) {
    if (entry.dataOffset !== null) return entry.dataOffset;
    if (entry.localHeaderOffset + 30 > this.size) throw new ZipError(`ZIP entry "${entry.name}" is cut short.`);
    const header = new Uint8Array(await this.blob.slice(entry.localHeaderOffset, entry.localHeaderOffset + 30).arrayBuffer());
    if (header.length !== 30) throw new ZipError(`ZIP entry "${entry.name}" is cut short.`);
    const view = viewOf(header);
    if (view.getUint32(0, true) !== LOCAL_HEADER_SIGNATURE) {
      throw new ZipError(`ZIP entry "${entry.name}" has a damaged local header.`);
    }
    const nameLength = view.getUint16(26, true);
    const extraLength = view.getUint16(28, true);
    const dataOffset = entry.localHeaderOffset + 30 + nameLength + extraLength;
    if (dataOffset + entry.compressedSize > this.size) {
      throw new ZipError(`ZIP entry "${entry.name}" is cut short.`);
    }
    entry.dataOffset = dataOffset;
    return dataOffset;
  }

  async open(path) {
    const entry = this.get(path);
    if (!entry) throw new ZipError(`The ZIP has no file named "${path}".`);
    this.assertReadable(entry);
    const dataOffset = await this.dataOffsetOf(entry);
    const size = entry.uncompressedSize;
    if (size === 0 && entry.crc32 !== 0) {
      throw new ZipError(`ZIP entry "${entry.name}" failed its checksum.`);
    }
    let crc = 0xffffffff;

    if (entry.method === 0) {
      let position = dataOffset;
      let remaining = size;
      return {
        size,
        read: async (length) => {
          if (!Number.isSafeInteger(length) || length < 0) throw new ZipError('Invalid payload read length.');
          if (length === 0) return new Uint8Array(0);
          if (length > remaining) throw new ZipError(`Tried to read past the end of "${entry.name}".`);
          let buffer;
          try {
            buffer = await this.blob.slice(position, position + length).arrayBuffer();
          } catch (error) {
            throw new ZipError(`Could not read "${entry.name}": ${error?.message || error}`);
          }
          const bytes = new Uint8Array(buffer);
          if (bytes.length !== length) throw new ZipError(`ZIP entry "${entry.name}" is cut short.`);
          position += length;
          remaining -= length;
          crc = updateCrc(crc, bytes);
          if (remaining === 0) assertChecksum(entry, crc);
          return bytes;
        },
      };
    }

    let reader;
    try {
      const compressed = this.blob.slice(dataOffset, dataOffset + entry.compressedSize).stream();
      reader = compressed.pipeThrough(new DecompressionStream('deflate-raw')).getReader();
    } catch (error) {
      throw new ZipError(`Could not decompress "${entry.name}": ${error?.message || error}`);
    }

    const chunks = [];
    let buffered = 0;
    let ended = false;
    let remaining = size;
    let readError = null;

    const cancelReader = async () => {
      try {
        await reader.cancel();
      } catch {
        // The stream may already be closed.
      }
    };

    const pull = async () => {
      let result;
      try {
        result = await reader.read();
      } catch (error) {
        readError = error;
        ended = true;
        throw new ZipError(`Could not decompress "${entry.name}": ${error?.message || error}`);
      }
      if (result.done) {
        ended = true;
        return;
      }
      if (result.value && result.value.length > 0) {
        chunks.push(result.value);
        buffered += result.value.length;
      }
    };

    if (size === 0) {
      while (buffered === 0 && !ended) await pull();
      await cancelReader();
      if (buffered > 0) {
        throw new ZipError(`ZIP entry "${entry.name}" is larger than its declared size.`);
      }
      assertChecksum(entry, crc);
    }

    return {
      size,
      read: async (length) => {
        if (!Number.isSafeInteger(length) || length < 0) throw new ZipError('Invalid payload read length.');
        if (length === 0) return new Uint8Array(0);
        if (length > remaining) throw new ZipError(`Tried to read past the end of "${entry.name}".`);
        const output = new Uint8Array(length);
        let written = 0;
        while (written < length) {
          while (buffered === 0 && !ended) await pull();
          if (buffered === 0) {
            throw new ZipError(
              `ZIP entry "${entry.name}" ended early${readError ? `: ${readError.message}` : '.'}`,
            );
          }
          const first = chunks[0];
          const take = Math.min(first.length, length - written);
          output.set(first.subarray(0, take), written);
          written += take;
          if (take === first.length) chunks.shift();
          else chunks[0] = first.subarray(take);
          buffered -= take;
        }
        remaining -= length;
        crc = updateCrc(crc, output);
        if (remaining === 0) {
          while (buffered === 0 && !ended) await pull();
          await cancelReader();
          if (buffered > 0) {
            throw new ZipError(`ZIP entry "${entry.name}" is larger than its declared size.`);
          }
          assertChecksum(entry, crc);
        }
        return output;
      },
    };
  }

  async readAll(path) {
    const handle = await this.open(path);
    const chunks = [];
    let total = 0;
    let remaining = handle.size;
    const chunkSize = 256 * 1024;
    while (remaining > 0) {
      const length = Math.min(chunkSize, remaining);
      const bytes = await handle.read(length);
      chunks.push(bytes);
      total += bytes.length;
      remaining -= length;
    }
    const output = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      output.set(chunk, offset);
      offset += chunk.length;
    }
    return output;
  }
}
