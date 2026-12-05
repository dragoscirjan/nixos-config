import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { unlink, writeFile } from 'node:fs/promises';
import { request } from 'node:http';
import { createServer } from 'node:net';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

export const loopback = '127.0.0.1';

async function availablePort() {
  const listener = createServer();
  listener.listen(0, loopback);
  await once(listener, 'listening');
  const { port } = listener.address();
  await new Promise(resolve => listener.close(resolve));
  return port;
}

async function catalog(response) {
  const chunks = [];
  let length = 0;
  for await (const chunk of response) {
    length += chunk.length;
    if (length > 1048576) throw new RangeError('Backend model catalog exceeds 1 MiB.');
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString());
}

async function ready(backend, signal) {
  while (true) {
    signal.throwIfAborted();
    const probe = AbortSignal.any([signal, AbortSignal.timeout(2000)]);
    try {
      const health = await backend.request('/health', { signal: probe });
      health.destroy();
      if (health.statusCode === 200) {
        const models = await backend.request('/v1/models', { signal: probe });
        if (models.statusCode === 200) {
          const result = await catalog(models);
          if (Array.isArray(result?.data) && result.data.length === 1 && result.data[0]?.id === backend.name) return;
        } else {
          models.destroy();
        }
      }
    } catch (cause) {
      if (!probe.aborted && !(cause instanceof SyntaxError)
        && !['ECONNREFUSED', 'ECONNRESET', 'EPIPE', 'ERR_STREAM_PREMATURE_CLOSE'].includes(cause.code)) throw cause;
    }
    await delay(200, undefined, { signal });
  }
}

export function llamaBackend(runtimeDir) {
  const keyFile = join(runtimeDir, 'key');
  let current;

  async function stop() {
    if (!current) return null;
    const { child, closed } = current;
    child.kill('SIGTERM');
    if (!await Promise.race([closed, delay(3000, false, { ref: false })])) {
      child.kill('SIGKILL');
      if (!await Promise.race([closed, delay(3000, false, { ref: false })])) {
        throw new Error('The owned llama-server did not exit.');
      }
    }
    current = undefined;
    await unlink(keyFile);
    return child.pid ?? null;
  }

  async function start(name, profile, signal) {
    signal.throwIfAborted();
    if (current?.name === name && !current.gone.signal.aborted) return current;
    await stop();
    const port = await availablePort();
    signal.throwIfAborted();
    const key = randomBytes(32).toString('hex');
    await writeFile(keyFile, `${key}\n`, { flag: 'wx', mode: 0o600 });
    const gone = new AbortController();
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith('LLAMA_ARG_')));
    const child = spawn(profile.executable, [
      '--host', loopback, '--port', String(port), '--model', profile.artifact, '--alias', name,
      '--ctx-size', String(profile.contextSize), '--parallel', '1', '--api-key-file', keyFile, '--no-webui',
    ], { env, stdio: 'ignore' });
    child.on('error', () => gone.abort());
    child.once('exit', () => gone.abort());
    const closed = new Promise(resolve => child.once('close', () => resolve(true)));
    const backend = {
      name, child, gone, closed,
      async request(path, { body, signal }) {
        const headers = { Authorization: `Bearer ${key}` };
        if (body !== undefined) {
          headers['Content-Type'] = 'application/json';
          headers['Content-Length'] = Buffer.byteLength(body);
        }
        // A fresh request never follows a redirect or replays a completion.
        const req = request({
          host: loopback, port, path, method: body === undefined ? 'GET' : 'POST', headers, signal, agent: false,
        });
        // Keep the error listener for a disconnect that happens after response headers.
        return new Promise((resolve, reject) => {
          req.on('error', reject);
          req.once('response', resolve);
          req.end(body);
        });
      },
    };
    current = backend;
    const startup = AbortSignal.any([signal, gone.signal, AbortSignal.timeout(180000)]);
    try {
      await ready(backend, startup);
      startup.throwIfAborted();
      return backend;
    } catch (cause) {
      await stop();
      throw new Error('llama-server failed to start or did not report the configured model ready.', { cause });
    }
  }

  return { start, stop };
}
