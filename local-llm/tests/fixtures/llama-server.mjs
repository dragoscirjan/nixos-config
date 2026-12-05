#!/usr/bin/env node
import { appendFile, readFile, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { basename } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { parseArgs } from 'node:util';

const { values } = parseArgs({ options: {
  host: { type: 'string' },
  port: { type: 'string' },
  model: { type: 'string' },
  alias: { type: 'string' },
  'ctx-size': { type: 'string' },
  parallel: { type: 'string' },
  'api-key-file': { type: 'string' },
  'no-webui': { type: 'boolean' },
} });
const events = `${values.model}.events`;
const record = event => appendFile(events, `${event}\n`);
await record(`start:${values.alias}`);
if (values.alias === 'broken') process.exit(17);
const key = (await readFile(values['api-key-file'], 'utf8')).trim();
const send = (res, status, body) => res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));
const server = createServer(async (req, res) => {
  if (req.url === '/health') return send(res, 200, { status: 'ok' });
  if (req.headers.authorization !== `Bearer ${key}`) return send(res, 401, {});
  if (req.url === '/v1/models') return send(res, 200, { data: [{ id: values.alias }] });
  if (req.url !== '/v1/chat/completions' || req.method !== 'POST') return send(res, 404, {});
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const request = JSON.parse(Buffer.concat(chunks).toString());
  if (request.model !== values.alias) return send(res, 404, {});
  await record(`chat:${values.alias}`);
  if (values.alias === 'misdirected') return send(res, 421, {});
  const content = `${basename(values.model)}:${values['ctx-size']}`;
  if (request.stream) {
    res.once('close', () => {
      if (!res.writableFinished) void record('disconnected');
    });
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.write(`data: ${JSON.stringify({ model: values.alias, choices: [{ delta: { content } }] })}\n\n`);
    while (!res.destroyed) {
      if (await stat(`${values.model}.finish`, { throwIfNoEntry: false })) {
        return res.end('data: [DONE]\n\n');
      }
      await delay(20);
    }
    return;
  }
  return send(res, 200, {
    object: 'chat.completion', model: values.alias, choices: [{ message: { role: 'assistant', content } }],
  });
});
server.listen(Number(values.port), values.host);
