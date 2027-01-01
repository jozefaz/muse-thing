import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm, symlink, writeFile } from 'node:fs/promises';
import { request } from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { contentTypeFor, createFlasherServer, parseArgs } from '../scripts/serve-flasher.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'docs');

async function withServer(options, callback) {
  const server = createFlasherServer(options);
  await new Promise((resolveListen, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolveListen);
  });
  const { port } = server.address();
  try {
    await callback(`http://127.0.0.1:${port}`);
  } finally {
    if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
    await new Promise((resolveClose) => server.close(resolveClose));
  }
}

function rawRequest(port, method, path) {
  return new Promise((resolveResponse, reject) => {
    const req = request({ host: '127.0.0.1', port, method, path }, (res) => {
      const chunks = [];
      res.on('data', (chunk) => chunks.push(chunk));
      res.on('end', () => resolveResponse({
        status: res.statusCode,
        headers: res.headers,
        body: Buffer.concat(chunks),
      }));
    });
    req.on('error', reject);
    req.end();
  });
}

test('content types cover flasher modules, wasm, and license text', () => {
  assert.equal(contentTypeFor('index.html'), 'text/html; charset=utf-8');
  assert.equal(contentTypeFor('flasher.js'), 'text/javascript; charset=utf-8');
  assert.equal(contentTypeFor('style.CSS'), 'text/css; charset=utf-8');
  assert.equal(contentTypeFor('flashthing_wasm_bg.wasm'), 'application/wasm');
  assert.equal(contentTypeFor('LICENSE'), 'text/plain; charset=utf-8');
  assert.equal(contentTypeFor('unknown.bin'), 'application/octet-stream');
});

test('parseArgs handles defaults, overrides, and invalid values', () => {
  const defaults = parseArgs([]);
  assert.equal(defaults.host, '127.0.0.1');
  assert.equal(defaults.port, 8000);
  assert.equal(parseArgs(['--port', '8123', '--host', 'localhost']).port, 8123);
  assert.equal(parseArgs(['--host', 'localhost']).host, 'localhost');
  assert.equal(parseArgs(['--root', 'docs']).root, resolve('docs'));
  assert.equal(parseArgs(['--help']).help, true);
  assert.throws(() => parseArgs(['--port', '0']), /1 to 65535/);
  assert.throws(() => parseArgs(['--port', 'abc']), /1 to 65535/);
  assert.throws(() => parseArgs(['--port']), /needs a value/);
  assert.throws(() => parseArgs(['--bogus']), /Unknown argument/);
});

test('root and /flasher redirect to /flasher/', async () => {
  await withServer({ root: ROOT }, async (base) => {
    const rootResponse = await fetch(`${base}/`, { redirect: 'manual' });
    assert.equal(rootResponse.status, 302);
    assert.equal(rootResponse.headers.get('location'), '/flasher/');

    const noSlash = await fetch(`${base}/flasher`, { redirect: 'manual' });
    assert.equal(noSlash.status, 302);
    assert.equal(noSlash.headers.get('location'), '/flasher/');
  });
});

test('serves the flasher page and JavaScript with expected headers', async () => {
  await withServer({ root: ROOT }, async (base) => {
    const page = await fetch(`${base}/flasher/`);
    assert.equal(page.status, 200);
    assert.equal(page.headers.get('content-type'), 'text/html; charset=utf-8');
    assert.equal(page.headers.get('cache-control'), 'no-store');
    assert.equal(page.headers.get('x-content-type-options'), 'nosniff');
    const html = await page.text();
    assert.match(html, /Muse Thing Web Flasher/);
    assert.match(html, /flasher\.js/);

    const script = await fetch(`${base}/flasher/flasher.js`);
    assert.equal(script.status, 200);
    assert.equal(script.headers.get('content-type'), 'text/javascript; charset=utf-8');
    assert.match(await script.text(), /latest-dev\.json/);

    const wasm = await fetch(`${base}/flasher/vendor/flashthing/flashthing_wasm_bg.wasm`, { method: 'HEAD' });
    assert.equal(wasm.status, 200);
    assert.equal(wasm.headers.get('content-type'), 'application/wasm');
    assert.ok(Number(wasm.headers.get('content-length')) > 1_000_000);
    assert.equal((await wasm.arrayBuffer()).byteLength, 0);
  });
});

test('supports HEAD, rejects other methods, and returns 404 for missing files', async () => {
  await withServer({ root: ROOT }, async (base) => {
    const port = Number(new URL(base).port);
    const head = await rawRequest(port, 'HEAD', '/flasher/');
    assert.equal(head.status, 200);
    assert.ok(Number(head.headers['content-length']) > 100);
    assert.equal(head.body.length, 0);

    const post = await rawRequest(port, 'POST', '/flasher/');
    assert.equal(post.status, 405);
    assert.equal(post.headers.allow, 'GET, HEAD');
    assert.match(post.body.toString('utf8'), /Method not allowed/);

    const missing = await fetch(`${base}/flasher/does-not-exist.js`);
    assert.equal(missing.status, 404);
    assert.match(await missing.text(), /Not found/);
  });
});

test('blocks path traversal, encoded traversal, and symlink escapes', async () => {
  const temp = await mkdtemp(join(tmpdir(), 'flasher-server-'));
  const root = join(temp, 'docs');
  const outside = join(temp, 'outside');
  await mkdir(join(root, 'flasher'), { recursive: true });
  await mkdir(outside, { recursive: true });
  await writeFile(join(root, 'flasher', 'index.html'), '<!doctype html><title>inside</title>\n');
  await writeFile(join(outside, 'secret.txt'), 'do not serve\n');
  try {
    let createdLink = true;
    try {
      await symlink(outside, join(root, 'escape'));
    } catch {
      createdLink = false;
    }
    await withServer({ root }, async (base) => {
      const port = Number(new URL(base).port);
      for (const path of [
        '/flasher/%2e%2e/%2e%2e/outside/secret.txt',
        '/flasher/%2e%2e%2f%2e%2e%2foutside%2fsecret.txt',
        '/flasher/%2e%2e%5c%2e%2e%5coutside%5csecret.txt',
        '/flasher/..%00/index.html',
      ]) {
        const response = await rawRequest(port, 'GET', path);
        if (response.status === 200) assert.fail(`Traversal path was served: ${path}`);
        assert.doesNotMatch(response.body.toString('utf8'), /do not serve/);
      }
      if (createdLink) {
        const escaped = await fetch(`${base}/escape/secret.txt`);
        assert.equal(escaped.status, 404);
        assert.doesNotMatch(await escaped.text(), /do not serve/);
      }
      const ok = await fetch(`${base}/flasher/`);
      assert.equal(ok.status, 200);
    });
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
});

test('directory without trailing slash redirects and index.html is used', async () => {
  const temp = await mkdtemp(join(tmpdir(), 'flasher-server-dir-'));
  try {
    await mkdir(join(temp, 'nested'), { recursive: true });
    await writeFile(join(temp, 'nested', 'index.html'), 'nested index\n');
    await withServer({ root: temp }, async (base) => {
      const redirect = await fetch(`${base}/nested`, { redirect: 'manual' });
      assert.equal(redirect.status, 302);
      assert.equal(redirect.headers.get('location'), '/nested/');
      const page = await fetch(`${base}/nested/`);
      assert.equal(page.status, 200);
      assert.equal(await page.text(), 'nested index\n');
    });
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
});
