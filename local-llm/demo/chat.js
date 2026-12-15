"use strict";

const { createServer } = require("node:http");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");

const [baseURL = "", model, portText] = process.argv.slice(2);
if (!model || !/^\d{1,5}$/.test(portText || "") || Number(portText) > 65535) {
  throw new Error("Expected a configured model alias and listen port");
}
let host;
let origin;
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1$/.test(baseURL)) {
  throw new Error("Expected an IPv4 loopback Local LLM /v1 URL");
}
const page = readFileSync(join(__dirname, "chat.html"));
const script = readFileSync(join(__dirname, "browser.js"));
let active = false;

function json(res, status, data) {
  if (res.destroyed) return;
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(data));
}

const server = createServer({ headersTimeout: 10_000, requestTimeout: 15_000 }, async (req, res) => {
  res.setHeader("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'");
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  if (req.headers.host !== host) return json(res, 403, { error: "Use the local chat address." });
  if (req.method === "GET" && req.url === "/") {
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    return res.end(page);
  }
  if (req.method === "GET" && req.url === "/browser.js") {
    res.writeHead(200, { "Content-Type": "text/javascript; charset=utf-8" });
    return res.end(script);
  }
  if (req.method !== "POST" || req.url !== "/chat") return json(res, 404, { error: "Not found." });
  if (req.headers.origin !== origin || req.headers["content-type"] !== "application/json") {
    return json(res, 403, { error: "Open the local chat page to send a message." });
  }
  const size = Number(req.headers["content-length"]);
  if (!Number.isSafeInteger(size) || size <= 0 || size > 98_304) {
    return json(res, 413, { error: "The conversation is too large." });
  }
  if (active) return json(res, 503, { error: "Wait for the current reply, then retry." });
  const abort = new AbortController();
  res.once("close", () => { if (!res.writableFinished) abort.abort(); });
  active = true;
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    let messages;
    try {
      ({ messages } = JSON.parse(Buffer.concat(chunks).toString("utf8")));
    } catch {
      return json(res, 400, { error: "Invalid chat request." });
    }
    if (!Array.isArray(messages) || messages.length < 1 || messages.length > 7 ||
        messages.length % 2 !== 1 || !messages.every((m, i) =>
          m && m.role === (i % 2 ? "assistant" : "user") &&
          typeof m.content === "string" && m.content.trim() && m.content.length <= 4000)) {
      return json(res, 400, { error: "Invalid chat messages." });
    }
    const request = await fetch(baseURL + "/chat/completions", {
      method: "POST",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model,
        messages: messages.map(({ role, content }) => ({ role, content })),
        max_tokens: 192,
      }),
      signal: AbortSignal.any([abort.signal, AbortSignal.timeout(240_000)]),
    });
    const result = await request.json();
    if (!request.ok) {
      const code = result?.error?.code;
      const message = ["server_busy", "backend_start_failed", "model_unavailable", "model_not_found"].includes(code)
        ? "Local LLM: " + code + "."
        : "Could not get a reply from Local LLM.";
      return json(res, 502, { error: message });
    }
    const reply = result.choices?.[0]?.message?.content;
    if (typeof reply !== "string" || !reply.trim()) {
      return json(res, 502, { error: "The model returned no text. Try another prompt." });
    }
    return json(res, 200, { reply });
  } catch {
    return json(res, 502, { error: "Could not get a reply from Local LLM." });
  } finally {
    active = false;
  }
});

server.on("error", (error) => {
  console.error("Chat listener failed:", error.code);
  process.exitCode = 1;
});
server.listen(Number(portText), "127.0.0.1", () => {
  const { port } = server.address();
  host = "127.0.0.1:" + port;
  origin = "http://" + host;
  console.log(JSON.stringify({ url: origin + "/", port }));
});
