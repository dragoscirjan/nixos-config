import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { chmod, copyFile, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const entry = fileURLToPath(new URL('../server.mjs', import.meta.url));
const fake = fileURLToPath(new URL('./fixtures/llama-server.mjs', import.meta.url));

async function serve(t, models = { 'ripple-fast': 2048, 'ripple-long': 4096 }) {
  const dir = await mkdtemp(join(tmpdir(), 'llm-test-'));
  const config = join(dir, 'config.json');
  const artifact = join(dir, 'test.gguf');
  const executable = join(dir, 'llama-server');
  await copyFile(fake, executable);
  await chmod(executable, 0o700);
  await writeFile(artifact, 'fixture, not model weights');
  await writeFile(config, JSON.stringify({
    port: 0,
    models: Object.fromEntries(Object.entries(models).map(([name, contextSize]) => [
      name, { backend: 'llama.cpp', executable, artifact, contextSize },
    ])),
  }));
  const app = spawn(process.execPath, [entry, 'serve', config], {
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderr = '';
  app.stderr.setEncoding('utf8').on('data', chunk => { stderr += chunk; });
  const exited = new Promise(resolve => app.once('exit', resolve));
  const lines = createInterface({ input: app.stdout });
  t.after(async () => {
    app.kill('SIGTERM');
    await exited;
    await rm(dir, { force: true, recursive: true });
  });
  for await (const line of lines) return { ...JSON.parse(line), artifact };
  assert.fail(`Public server did not start: ${stderr}`);
}

function complete(url, model, options = {}, signal) {
  return fetch(`${url}/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model, messages: [{ role: 'user', content: 'Fixture input' }], ...options }),
    signal,
  });
}

test('lists configured model names without starting llama.cpp', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t);
  const response = await fetch(`${url}/models`);
  assert.equal(response.status, 200);
  const models = await response.json();
  assert.equal(models.object, 'list');
  assert.deepEqual(models.data.map(({ id, object }) => [id, object]), [
    ['ripple-fast', 'model'], ['ripple-long', 'model'],
  ]);
  assert.deepEqual(await events(artifact), []);
});

test('chooses the named settings for the same artifact through one URL', { timeout: 5000 }, async t => {
  const { url } = await serve(t);
  for (const [name, content] of [['ripple-fast', 'test.gguf:2048'], ['ripple-long', 'test.gguf:4096']]) {
    const response = await complete(url, name);
    assert.equal(response.status, 200);
    const answer = await response.json();
    assert.equal(answer.model, name);
    assert.equal(answer.choices[0].message.content, content);
  }
});

test('delivers an SSE frame before the backend completes, followed by DONE', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t);
  const response = await complete(url, 'ripple-fast', { stream: true }, t.signal);
  assert.match(response.headers.get('content-type'), /^text\/event-stream/);
  const stream = response.body.pipeThrough(new TextDecoderStream()).getReader();
  // Read only until the first frame; the fixture cannot finish until explicitly released.
  let received = '';
  while (!received.includes('\n\n')) {
    const { value, done } = await stream.read();
    assert.equal(done, false);
    received += value;
  }
  assert.match(received, /^data: .*test\.gguf:2048.*\n\n$/);
  await writeFile(`${artifact}.finish`, 'release');
  for (;;) {
    const { value, done } = await stream.read();
    if (done) break;
    received += value;
  }
  assert.match(received, /data: \[DONE\]\n\n$/);
});

async function control(command, socket, name) {
  const args = [entry, command, socket, ...(name ? [name] : [])];
  const { stdout } = await promisify(execFile)(process.execPath, args, { timeout: 5000 });
  return JSON.parse(stdout);
}

test('stops the owned process and restarts it without changing the public URL', { timeout: 7000 }, async t => {
  const { url, controlSocket } = await serve(t);
  const publicStop = await fetch(new URL('/stop', url), { method: 'POST' });
  assert.equal(publicStop.status, 404);
  await publicStop.json();
  const start = await control('start', controlSocket, 'ripple-fast');
  assert.ok(Number.isInteger(start.pid));
  assert.doesNotThrow(() => process.kill(start.pid, 0));
  assert.equal((await control('stop', controlSocket)).pid, start.pid);
  assert.throws(() => process.kill(start.pid, 0), { code: 'ESRCH' });
  assert.equal((await fetch(`${url}/models`)).status, 200);
  const restart = await control('start', controlSocket, 'ripple-fast');
  assert.notEqual(restart.pid, start.pid);
  const response = await complete(url, 'ripple-fast');
  assert.equal(response.status, 200);
  assert.equal((await response.json()).model, 'ripple-fast');
});

async function events(artifact) {
  try {
    return (await readFile(`${artifact}.events`, 'utf8')).trim().split('\n');
  } catch (cause) {
    if (cause.code === 'ENOENT') return [];
    throw cause;
  }
}

test('rejects an unknown model without launching a fallback', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t);
  const response = await complete(url, 'ripple-missing');
  assert.equal(response.status, 404);
  assert.equal((await response.json()).error.code, 'model_not_found');
  assert.deepEqual(await events(artifact), []);
});

test('reports startup failure without falling back and can serve the next request', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t, { broken: 2048, 'ripple-fast': 2048 });
  const failed = await complete(url, 'broken');
  assert.equal(failed.status, 503);
  assert.equal((await failed.json()).error.code, 'backend_start_failed');
  assert.deepEqual(await events(artifact), ['start:broken']);
  const response = await complete(url, 'ripple-fast');
  assert.equal(response.status, 200);
  assert.equal((await response.json()).model, 'ripple-fast');
});

test('disconnect closes the upstream stream without replay', { timeout: 7000 }, async t => {
  const { url, artifact } = await serve(t);
  const client = new AbortController();
  const response = await complete(url, 'ripple-fast', { stream: true }, AbortSignal.any([client.signal, t.signal]));
  const reader = response.body.getReader();
  assert.equal((await reader.read()).done, false);
  client.abort();
  while (!(await events(artifact)).includes('disconnected')) await delay(20, undefined, { signal: t.signal });
  const next = await complete(url, 'ripple-fast', { messages: [{ role: 'user', content: 'Different fixture input' }] });
  assert.equal(next.status, 200);
  assert.equal((await next.json()).model, 'ripple-fast');
  assert.deepEqual(await events(artifact), ['start:ripple-fast', 'chat:ripple-fast', 'disconnected', 'chat:ripple-fast']);
});

test('does not replay a completion after an upstream 421', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t, { misdirected: 2048 });
  const response = await complete(url, 'misdirected');
  assert.equal(response.status, 502);
  assert.equal((await response.json()).error.code, 'backend_rejected_request');
  assert.deepEqual(await events(artifact), ['start:misdirected', 'chat:misdirected']);
});

test('rejects unsupported options before starting a model', { timeout: 5000 }, async t => {
  const { url, artifact } = await serve(t);
  const response = await complete(url, 'ripple-fast', { audio: { voice: 'alloy', format: 'wav' } });
  assert.equal(response.status, 400);
  assert.equal((await response.json()).error.code, 'unsupported_option');
  assert.deepEqual(await events(artifact), []);
});
