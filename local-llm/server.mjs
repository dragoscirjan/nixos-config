import { once } from 'node:events';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createServer, request } from 'node:http';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { llamaBackend, loopback } from './llama-backend.mjs';

const json = (res, status, data) => {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', Connection: 'close' });
  res.end(JSON.stringify(data));
};

class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function sendError(res, status, code, message) {
  if (res.destroyed) return;
  if (res.headersSent) {
    res.destroy();
  } else {
    json(res, status, { error: { code, message, type: status < 500 ? 'invalid_request_error' : 'server_error' } });
  }
}

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function integer(value, minimum, maximum) {
  return Number.isInteger(value) && value >= minimum && value <= maximum;
}

async function readConfig(path) {
  const config = JSON.parse(await readFile(path, 'utf8'));
  if (!object(config)) throw new Error('Expected a JSON configuration object.');
  const { port = 8080, models } = config;
  if (Object.keys(config).some(key => key !== 'port' && key !== 'models')
    || !integer(port, 0, 65535) || !object(models) || !Object.keys(models).length) {
    throw new Error('Configure a valid port and at least one named model.');
  }
  const profiles = new Map(Object.entries(models));
  const profileFields = new Set(['backend', 'executable', 'artifact', 'contextSize']);
  for (const [name, profile] of profiles) {
    if (!/^[\w.-]{1,64}$/.test(name) || !object(profile) || profile.backend !== 'llama.cpp'
      || Object.keys(profile).some(key => !profileFields.has(key))
      || ![profile.executable, profile.artifact].every(value => typeof value === 'string' && isAbsolute(value) && !value.includes('\0'))
      || !integer(profile.contextSize, 1, 2147483647)) {
      throw new Error('Each model needs a valid name, llama.cpp backend, absolute executable and artifact paths, and positive contextSize.');
    }
  }
  return { port, profiles };
}

async function readJson(req) {
  if (req.headers['content-type']?.split(';')[0].trim().toLowerCase() !== 'application/json') {
    throw new ApiError(415, 'invalid_content_type', 'Use Content-Type: application/json.');
  }
  const chunks = [];
  let length = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    length += chunk.length;
    if (length > 1048576) throw new ApiError(413, 'request_too_large', 'JSON body exceeds 1 MiB.');
    chunks.push(chunk);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString());
  } catch {
    throw new ApiError(400, 'invalid_json', 'Expected a JSON request body.');
  }
}

const roles = new Set(['system', 'user', 'assistant']);
const chatFields = new Set(['model', 'messages', 'stream', 'max_tokens', 'temperature', 'top_p']);

function checkChat(body) {
  if (!object(body) || typeof body.model !== 'string' || !body.model
    || !Array.isArray(body.messages) || !body.messages.length
    || !body.messages.every(message => object(message) && roles.has(message.role)
      && typeof message.content === 'string' && Object.keys(message).length === 2)) {
    throw new ApiError(400, 'invalid_chat', 'Use a model name and text messages with system, user, or assistant roles.');
  }
  if (Object.keys(body).some(key => !chatFields.has(key))) {
    throw new ApiError(400, 'unsupported_option', 'This server supports only model, messages, stream, max_tokens, temperature, and top_p.');
  }
  const between = (value, limit) => typeof value === 'number' && value >= 0 && value <= limit;
  if (('stream' in body && typeof body.stream !== 'boolean')
    || ('max_tokens' in body && !integer(body.max_tokens, 1, 2147483647))
    || ('temperature' in body && !between(body.temperature, 2)) || ('top_p' in body && !between(body.top_p, 1))) {
    throw new ApiError(400, 'invalid_option', 'Check the types and ranges of the completion options.');
  }
}

async function proxyChat(req, res, start) {
  if (res.destroyed) return;
  const disconnected = new AbortController();
  res.once('close', () => { if (!res.writableFinished) disconnected.abort(); });
  const signal = AbortSignal.any([disconnected.signal, AbortSignal.timeout(600000)]);
  const body = await readJson(req);
  checkChat(body);
  const backend = await start(body.model, signal);
  signal.throwIfAborted();
  const upstream = await backend.request('/v1/chat/completions', { body: JSON.stringify(body), signal });
  if (upstream.statusCode !== 200) {
    upstream.destroy();
    const status = upstream.statusCode;
    // 421 describes our upstream connection, not the client; some clients replay it automatically.
    throw new ApiError(status >= 400 && status < 500 && status !== 421 ? status : 502,
      'backend_rejected_request', 'llama-server did not accept the completion request.');
  }
  res.writeHead(200, {
    'Content-Type': upstream.headers['content-type'] ?? 'application/json',
    'Cache-Control': 'no-store', Connection: 'close',
  });
  await pipeline(upstream, res, { signal });
}

async function serve(configPath) {
  const { port, profiles } = await readConfig(configPath);
  const runtime = await mkdtemp(join(tmpdir(), 'llm-'));
  const controlSocket = join(runtime, 'ctl');
  const backend = llamaBackend(runtime);
  const shuttingDown = new AbortController();
  let active = null;

  function run(operation) {
    if (active || shuttingDown.signal.aborted) {
      throw new ApiError(503, 'server_busy', 'The server is handling another model operation or shutting down.');
    }
    active = Promise.resolve().then(operation).finally(() => { active = null; });
    return active;
  }

  async function start(name, signal) {
    const profile = profiles.get(name);
    if (!profile) throw new ApiError(404, 'model_not_found', 'The requested model is not configured.');
    try {
      return await backend.start(name, profile, signal);
    } catch {
      throw new ApiError(503, 'backend_start_failed', 'llama-server could not start or did not report the configured model ready.');
    }
  }

  async function handle(req, res) {
    const port = server.address().port;
    const hosts = [`${loopback}:${port}`, `localhost:${port}`];
    if (port === 80) hosts.push(loopback, 'localhost');
    if (req.headers.origin !== undefined || !hosts.includes(req.headers.host)) {
      throw new ApiError(403, 'local_only', 'Use the loopback API from a local client.');
    }
    if (req.method === 'GET' && req.url === '/v1/models') {
      json(res, 200, {
        object: 'list',
        data: [...profiles.keys()].map(id => ({ id, object: 'model', created: 0, owned_by: 'local' })),
      });
    } else if (req.method === 'POST' && req.url === '/v1/chat/completions') {
      await run(() => proxyChat(req, res, start));
    } else {
      throw new ApiError(404, 'not_found', 'Unknown API endpoint.');
    }
  }

  async function operate(req, res) {
    if (req.method === 'POST' && req.url === '/stop') {
      const pid = await run(backend.stop);
      json(res, 200, { pid });
    } else if (req.method === 'POST' && req.url === '/start') {
      const body = await readJson(req);
      const { child } = await run(() => start(body?.model, shuttingDown.signal));
      json(res, 200, { pid: child.pid });
    } else {
      throw new ApiError(404, 'not_found', 'Unknown operator command.');
    }
  }

  function http(handler) {
    const listener = createServer({
      headersTimeout: 10000, requestTimeout: 15000, connectionsCheckingInterval: 1000,
    }, (req, res) => {
      handler(req, res).catch(cause => {
        if (cause instanceof ApiError) sendError(res, cause.status, cause.code, cause.message);
        else sendError(res, 502, 'backend_unavailable', 'The backend operation failed or was interrupted.');
      });
    });
    listener.maxConnections = 32;
    return listener;
  }

  const server = http(handle);
  const control = http(operate);
  try {
    if (Buffer.byteLength(controlSocket) > 103) throw new Error('Use a shorter TMPDIR for the control socket.');
    control.listen(controlSocket);
    await once(control, 'listening');
    server.listen(port, loopback);
    await once(server, 'listening');
  } catch (cause) {
    control.close();
    await rm(runtime, { recursive: true, force: true });
    throw cause;
  }
  async function shutdown() {
    if (shuttingDown.signal.aborted) return;
    shuttingDown.abort();
    for (const listener of [server, control]) {
      listener.close();
      listener.closeAllConnections();
    }
    await active?.catch(() => {});
    await backend.stop();
    await rm(runtime, { recursive: true, force: true });
  }
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => shutdown().catch(() => {
      console.error('Failed to clean up the owned backend.');
      process.exitCode = 1;
    }));
  }
  console.log(JSON.stringify({ url: `http://${loopback}:${server.address().port}/v1`, controlSocket }));
}

async function control(command, socketPath, name) {
  const body = JSON.stringify({ model: name });
  const req = request({
    socketPath, path: `/${command}`, method: 'POST', signal: AbortSignal.timeout(190000),
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
  });
  const response = once(req, 'response');
  req.end(body);
  const [res] = await response;
  const data = await readJson(res);
  if (res.statusCode !== 200) throw new Error(data.error.message);
  console.log(JSON.stringify(data));
}

try {
  const [command, path, name, ...extra] = process.argv.slice(2);
  if (path && !extra.length && command === 'serve' && !name) await serve(path);
  else if (path && !extra.length && (command === 'start' && name || command === 'stop' && !name)) {
    await control(command, path, name);
  } else {
    throw new Error('Usage: node local-llm/server.mjs serve CONFIG.json | start CONTROL_SOCKET MODEL | stop CONTROL_SOCKET');
  }
} catch (cause) {
  console.error(cause instanceof SyntaxError ? 'Configuration is not valid JSON.' : cause.message);
  process.exitCode = 1;
}
