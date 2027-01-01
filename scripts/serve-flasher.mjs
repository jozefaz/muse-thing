#!/usr/bin/env node
// Serve docs/ on localhost for the static WebUSB flasher.
// Usage: node scripts/serve-flasher.mjs [--port 8000] [--host 127.0.0.1] [--root docs]

import { createServer } from 'node:http';
import { createReadStream } from 'node:fs';
import { realpath, stat } from 'node:fs/promises';
import { basename, dirname, extname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = resolve(SCRIPT_DIR, '..', 'docs');
const DEFAULT_HOST = '127.0.0.1';
const DEFAULT_PORT = 8000;

const MIME_TYPES = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.htm', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.map', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.wasm', 'application/wasm'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.woff', 'font/woff'],
  ['.woff2', 'font/woff2'],
  ['.txt', 'text/plain; charset=utf-8'],
  ['.md', 'text/markdown; charset=utf-8'],
]);

export function contentTypeFor(filePath) {
  const extension = extname(filePath).toLowerCase();
  if (MIME_TYPES.has(extension)) return MIME_TYPES.get(extension);
  if (basename(filePath).toLowerCase() === 'license') return 'text/plain; charset=utf-8';
  return 'application/octet-stream';
}

function isWithin(root, candidate) {
  const rel = relative(root, candidate);
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel));
}

function encodePath(segments, trailingSlash) {
  if (segments.length === 0) return '/';
  return `/${segments.map((segment) => encodeURIComponent(segment)).join('/')}${trailingSlash ? '/' : ''}`;
}

function sendText(res, method, status, message, extraHeaders = {}) {
  const body = Buffer.from(`${message}\n`, 'utf8');
  res.writeHead(status, {
    'Content-Type': 'text/plain; charset=utf-8',
    'Content-Length': String(body.length),
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    ...extraHeaders,
  });
  if (method === 'HEAD') res.end();
  else res.end(body);
}

function redirect(res, location) {
  res.writeHead(302, {
    Location: location,
    'Content-Length': '0',
    'Cache-Control': 'no-store',
  });
  res.end();
}

async function handleRequest(req, res, rootDir) {
  const method = req.method ?? 'GET';
  if (method !== 'GET' && method !== 'HEAD') {
    sendText(res, method, 405, 'Method not allowed.', { Allow: 'GET, HEAD' });
    return;
  }

  let url;
  try {
    url = new URL(req.url ?? '/', 'http://localhost');
  } catch {
    sendText(res, method, 400, 'Bad request.');
    return;
  }

  let pathname;
  try {
    pathname = decodeURIComponent(url.pathname);
  } catch {
    sendText(res, method, 400, 'Bad request.');
    return;
  }
  if (pathname.includes('\0')) {
    sendText(res, method, 400, 'Bad request.');
    return;
  }

  // Treat backslash as a separator so an encoded Windows-style traversal
  // cannot escape the docs root when the server runs on Windows.
  pathname = pathname.replace(/\\/g, '/');
  const segments = pathname.split('/').filter((segment) => segment.length > 0);
  if (segments.some((segment) => segment === '..' || segment === '.')) {
    sendText(res, method, 400, 'Bad request.');
    return;
  }

  if (pathname === '/') {
    redirect(res, '/flasher/');
    return;
  }
  if (segments.length === 1 && segments[0] === 'flasher' && !pathname.endsWith('/')) {
    redirect(res, '/flasher/');
    return;
  }

  let rootReal;
  try {
    rootReal = await realpath(rootDir);
  } catch {
    sendText(res, method, 500, 'The flasher docs folder was not found.');
    return;
  }

  let candidate = resolve(rootReal, ...segments);
  if (!isWithin(rootReal, candidate)) {
    sendText(res, method, 404, 'Not found.');
    return;
  }

  let info;
  try {
    info = await stat(candidate);
  } catch {
    sendText(res, method, 404, 'Not found.');
    return;
  }

  if (info.isDirectory()) {
    if (!pathname.endsWith('/')) {
      redirect(res, encodePath(segments, true));
      return;
    }
    candidate = resolve(candidate, 'index.html');
    if (!isWithin(rootReal, candidate)) {
      sendText(res, method, 404, 'Not found.');
      return;
    }
    try {
      info = await stat(candidate);
    } catch {
      sendText(res, method, 404, 'Not found.');
      return;
    }
  }

  if (!info.isFile()) {
    sendText(res, method, 404, 'Not found.');
    return;
  }

  let fileReal;
  try {
    fileReal = await realpath(candidate);
  } catch {
    sendText(res, method, 404, 'Not found.');
    return;
  }
  if (!isWithin(rootReal, fileReal)) {
    sendText(res, method, 404, 'Not found.');
    return;
  }

  res.writeHead(200, {
    'Content-Type': contentTypeFor(fileReal),
    'Content-Length': String(info.size),
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  if (method === 'HEAD' || info.size === 0) {
    res.end();
    return;
  }

  const stream = createReadStream(fileReal);
  stream.on('error', () => {
    if (!res.headersSent) sendText(res, method, 500, 'Could not read the requested file.');
    else res.destroy();
  });
  stream.pipe(res);
}

export function createFlasherServer(options = {}) {
  const rootDir = resolve(options.root ?? DEFAULT_ROOT);
  return createServer((req, res) => {
    handleRequest(req, res, rootDir).catch(() => {
      if (!res.headersSent) sendText(res, req.method ?? 'GET', 500, 'Internal server error.');
      else res.destroy();
    });
  });
}

export function parseArgs(argv) {
  const options = {
    host: DEFAULT_HOST,
    port: DEFAULT_PORT,
    root: DEFAULT_ROOT,
  };

  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === '-h' || arg === '--help') {
      options.help = true;
    } else if (arg === '--port' || arg === '--host' || arg === '--root') {
      const value = argv[index + 1];
      if (value === undefined || value.startsWith('--')) {
        throw new Error(`${arg} needs a value.`);
      }
      index += 1;
      if (arg === '--port') {
        if (!/^\d+$/.test(value)) throw new Error('Port must be a number from 1 to 65535.');
        const port = Number(value);
        if (port < 1 || port > 65535) throw new Error('Port must be a number from 1 to 65535.');
        options.port = port;
      } else if (arg === '--host') {
        if (!value.trim()) throw new Error('Host must not be empty.');
        options.host = value.trim();
      } else {
        options.root = resolve(value);
      }
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }
  return options;
}

function printUsage() {
  console.log(`Usage: node scripts/serve-flasher.mjs [options]

Serve the static Muse Thing web flasher on localhost.

Options:
  --port <port>   Port to listen on (default ${DEFAULT_PORT})
  --host <host>   Address to bind (default ${DEFAULT_HOST})
  --root <dir>    Folder to serve (default: docs next to this script)
  -h, --help      Show this help

Open http://localhost:<port>/flasher/ in desktop Chrome or Edge.`);
}

function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(`Error: ${error.message}`);
    printUsage();
    process.exit(2);
  }
  if (options.help) {
    printUsage();
    return;
  }

  const server = createFlasherServer({ root: options.root });
  server.on('error', (error) => {
    if (error.code === 'EADDRINUSE') {
      console.error(`Port ${options.port} is already in use. Stop the other server or use --port with another port.`);
    } else {
      console.error(`Could not start the flasher server: ${error.message}`);
    }
    process.exit(1);
  });
  server.listen(options.port, options.host, () => {
    const address = server.address();
    const port = typeof address === 'object' && address ? address.port : options.port;
    const shownHost = options.host === '0.0.0.0' || options.host === '::' ? 'localhost' : options.host;
    console.log('Muse Thing web flasher is running:');
    console.log(`  http://${shownHost}:${port}/flasher/`);
    console.log(`Serving ${options.root} on ${options.host}:${port}. Press Ctrl+C to stop.`);
  });

  const stop = () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1000).unref();
  };
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

const isMain = process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url;
if (isMain) main();
