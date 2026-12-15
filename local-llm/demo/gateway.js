"use strict";

// Disposable inference-only HTTPS gateway. The browser chat and operator socket
// are separate services, never destinations of this listener.
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const net = require("node:net");

const loopback = "127.0.0.1";
const [source, keyFile, certificate, tlsKey, portText, lanAddress, lanRange] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1$/.test(source || "") || !keyFile || !certificate || !tlsKey ||
    !/^\d{1,5}$/.test(portText || "") || Number(portText) > 65535) {
  throw new Error("Expected a loopback /v1 endpoint, key path, TLS directory and listen port");
}
const targetPort = Number(new URL(source).port);
const subnet = new net.BlockList();
if (lanAddress !== undefined) {
  const [network, bits] = (lanRange || "").split("/");
  if (!net.isIPv4(lanAddress) || lanAddress === loopback || !net.isIPv4(network) || !/^\d{1,2}$/.test(bits || "") ||
      Number(bits) < 8 || Number(bits) > 32) throw new Error("Invalid LAN listener or subnet");
  subnet.addSubnet(network, Number(bits), "ipv4");
  if (!subnet.check(lanAddress, "ipv4")) throw new Error("LAN listener is not in its allowed subnet");
}

const token = crypto.randomBytes(32).toString("base64url");
const bearer = Buffer.from(`Bearer ${token}`);
const allowed = new Set(["GET /v1/models", "POST /v1/chat/completions"]);
const tls = {
  key: fs.readFileSync(tlsKey),
  cert: fs.readFileSync(certificate),
  minVersion: "TLSv1.2",
  headersTimeout: 8000,
  requestTimeout: 20000,
  maxHeaderSize: 8192,
};
let inFlight = 0;

function error(res, status, code, message) {
  if (res.destroyed || res.writableEnded) return;
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Connection": "close" });
  res.end(JSON.stringify({ error: { code, message } }));
}

function authenticated(req) {
  const given = req.headers.authorization;
  if (typeof given !== "string") return false;
  const actual = Buffer.from(given);
  return actual.length === bearer.length && crypto.timingSafeEqual(actual, bearer);
}

function serve(req, res, isLan) {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  if (isLan && !(req.socket.remoteAddress && subnet.check(req.socket.remoteAddress, "ipv4"))) {
    return error(res, 403, "outside_lan", "This listener accepts clients on the local subnet only.");
  }
  if (!authenticated(req)) {
    res.setHeader("WWW-Authenticate", "Bearer");
    return error(res, 401, "invalid_api_key", "Send the current startup key as a bearer token.");
  }
  if (!allowed.has(`${req.method} ${req.url}`)) {
    return error(res, 404, "route_not_found", "This gateway serves inference routes only.");
  }
  const hasBody = req.method === "POST";
  const length = req.headers["content-length"];
  if (req.headers["transfer-encoding"] || req.headers["content-encoding"] ||
      (!hasBody && length !== undefined && length !== "0")) {
    return error(res, 400, "invalid_request", "Unexpected request body or encoding.");
  }
  if (hasBody && (!/^\d{1,7}$/.test(length || "") || Number(length) < 1 || Number(length) > 1_048_576)) {
    return error(res, 413, "invalid_length", "Send a JSON body with Content-Length of up to 1 MiB.");
  }
  if (hasBody && !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(req.headers["content-type"] || "")) {
    return error(res, 415, "invalid_content_type", "Send application/json.");
  }
  if (inFlight >= 8) return error(res, 503, "server_busy", "Too many active API requests.");
  inFlight++;

  // Deliberately do not forward callers' bearer tokens, cookies or arbitrary headers.
  const headers = hasBody ? { "Content-Type": "application/json", "Content-Length": length } : {};
  const upstream = http.request({
    hostname: loopback, port: targetPort, method: req.method, path: req.url, headers, agent: false,
  });
  const deadline = setTimeout(() => upstream.destroy(new Error("Upstream timeout")), 620_000);
  res.once("close", () => {
    clearTimeout(deadline);
    inFlight--;
    if (!res.writableFinished) upstream.destroy();
  });
  req.once("error", () => upstream.destroy());
  upstream.once("error", () => {
    if (res.headersSent) res.destroy();
    else error(res, 502, "upstream_unavailable", "Local LLM did not complete the request.");
  });
  upstream.once("response", (body) => {
    body.once("error", () => res.destroy());
    if (res.destroyed) return body.destroy();
    res.writeHead(body.statusCode || 502, {
      "Content-Type": body.headers["content-type"] || "application/json",
    });
    res.flushHeaders();
    body.pipe(res);
  });
  if (hasBody) req.pipe(upstream);
  else upstream.end();
}

function listener(isLan) {
  const server = https.createServer(tls, (req, res) => serve(req, res, isLan));
  server.on("checkContinue", (_req, res) => error(res, 417, "invalid_expectation", "Send without Expect."));
  server.maxConnections = 32;
  server.keepAliveTimeout = 2500;
  return server;
}

const local = listener(false);
const lan = lanAddress ? listener(true) : null;

function listen(server, address) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(Number(portText), address, () => {
      server.removeListener("error", reject);
      server.on("error", () => process.exit(1));
      resolve(server.address().port);
    });
  });
}

(async () => {
  const [loopbackPort, lanPort] = await Promise.all([
    listen(local, loopback), lan ? listen(lan, lanAddress) : null,
  ]);
  fs.writeFileSync(keyFile, token + "\n", { mode: 0o600, flag: "wx" });
  process.on("exit", () => { fs.rmSync(keyFile, { force: true }); });
  for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => process.exit(0));
  console.log(JSON.stringify({ loopbackPort, lanPort }));
})().catch((err) => {
  console.error("API gateway could not start:", err.code || err.name);
  process.exit(1);
});
