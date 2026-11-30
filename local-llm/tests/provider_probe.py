"""Opt-in provider load/release observations; never a native certification claim."""

import argparse
from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import signal
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


STREAM_PROMPT = "Count from 1 to 300, writing each number on its own line."


class ProbeFailure(RuntimeError):
    pass


def observe_disconnect(disconnect, report):
    disconnect()
    report["cancellation"] = {
        "clientDisconnected": True,
        "clientDisconnectedAt": datetime.now(UTC).isoformat(),
        "providerStopped": "not-observed",
    }
    # Leave a window to distinguish provider cancellation from a later unload.
    threading.Event().wait(2)


def record_release_request(report):
    if "cancellation" in report:
        report["cancellation"]["releaseRequestedAt"] = datetime.now(UTC).isoformat()


@contextmanager
def observation_deadline(seconds):
    if seconds <= 0:
        raise ProbeFailure("provider observation deadline exceeded")
    if any(signal.getitimer(signal.ITIMER_REAL)):
        raise ProbeFailure(
            "observation timer is already in use; no provider operation attempted"
        )
    previous = signal.getsignal(signal.SIGALRM)

    def expired(_signum, _frame):
        raise ProbeFailure(
            "provider observation deadline exceeded; inspect release state before retrying"
        )

    signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Transport:
    def __init__(self, url, timeout, token=None):
        try:
            parsed = urllib.parse.urlsplit(url)
            valid_origin = (
                parsed.scheme in {"http", "https"}
                and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                and (parsed.port is None or parsed.port > 0)
                and parsed.username is None
                and parsed.password is None
                and not parsed.query
                and not parsed.fragment
                and parsed.path in {"", "/"}
            )
        except ValueError:
            valid_origin = False
        if not valid_origin:
            raise ProbeFailure(
                "provider URL must be an explicit loopback origin without credentials"
            )
        self.origin = url.rstrip("/")
        self.deadline = self.hard_deadline = time.monotonic() + timeout
        self.observation_cutoff = self.hard_deadline - min(5, timeout / 4)
        self.token = token
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirects()
        )

    @contextmanager
    def phase(self, *, cleanup=False):
        # Reserve part of the overall budget for identity recheck and release.
        self.deadline = self.hard_deadline if cleanup else self.observation_cutoff
        try:
            with observation_deadline(self.deadline - time.monotonic()):
                yield
        finally:
            self.deadline = self.hard_deadline

    @contextmanager
    def open(self, path, body=None):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ProbeFailure(
                "provider observation deadline exceeded; release remains unconfirmed"
            )
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(
            self.origin + path,
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
        )
        try:
            with self.opener.open(request, timeout=remaining) as response:
                yield response
        except urllib.error.HTTPError as error:
            raise ProbeFailure(
                f"provider rejected an operation: HTTP {error.code}"
            ) from error
        except (OSError, HTTPException, ValueError) as error:
            if time.monotonic() >= self.deadline:
                raise ProbeFailure("provider observation deadline exceeded") from error
            raise ProbeFailure(
                "provider operation failed; inspect the provider before retrying"
            ) from error

    def request(self, path, body=None):
        with self.open(path, body) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ProbeFailure("provider response exceeds the observation limit")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ProbeFailure("provider returned an unexpected response envelope")
            return result

    def disconnect_after_output(self, path, body, *, sse=False):
        with self.open(path, body) as response:
            for _ in range(64):
                line = response.readline(16 * 1024 + 1)
                if not line or len(line) > 16 * 1024:
                    break
                if sse:
                    if not line.startswith(b"data:"):
                        continue
                    line = line.removeprefix(b"data:").strip()
                    if line == b"[DONE]":
                        break
                    event = json.loads(line)
                    choices = event.get("choices") if isinstance(event, dict) else None
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = choices[0]
                    if (
                        not isinstance(choice, dict)
                        or choice.get("finish_reason") is not None
                    ):
                        break
                    delta = choice.get("delta")
                    output = delta.get("content") if isinstance(delta, dict) else None
                else:
                    event = json.loads(line)
                    if not isinstance(event, dict) or event.get("done") is not False:
                        break
                    output = event.get("response")
                if isinstance(output, str) and output:
                    return
        raise ProbeFailure("no non-final output observed before disconnect")


def inventory_entries(payload, fields):
    models = payload.get("models")
    if not isinstance(models, list) or any(
        not isinstance(model, dict)
        or any(
            not isinstance(model.get(field), str) or not model[field]
            for field in fields
        )
        for model in models
    ):
        raise ProbeFailure("provider inventory has an invalid shape")
    return models


class LMStudio:
    def __init__(self, transport):
        self.transport = transport

    def inventory(self):
        models = inventory_entries(self.transport.request("/api/v1/models"), ["key"])
        for model in models:
            instances = model.get("loaded_instances")
            if not isinstance(instances, list) or any(
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not item["id"]
                for item in instances
            ):
                raise ProbeFailure(
                    "LM Studio loaded-instance inventory has an invalid shape"
                )
        return models

    def load(self, model):
        return self.transport.request(
            "/api/v1/models/load",
            {
                "model": model,
                "context_length": 512,
                "echo_load_config": True,
            },
        )

    def cancel_stream(self, handle):
        self.transport.disconnect_after_output(
            "/v1/chat/completions",
            {
                "model": handle,
                "messages": [{"role": "user", "content": STREAM_PROMPT}],
                "stream": True,
                "max_tokens": 256,
            },
            sse=True,
        )

    def unload(self, handle):
        self.transport.request("/api/v1/models/unload", {"instance_id": handle})


class Ollama:
    def __init__(self, transport):
        self.transport = transport

    def installed(self):
        return inventory_entries(
            self.transport.request("/api/tags"), ["name", "digest"]
        )

    def inventory(self):
        return inventory_entries(self.transport.request("/api/ps"), ["name", "digest"])

    def version(self):
        return self.transport.request("/api/version").get("version", "unreported")

    def preload(self, model):
        self.transport.request(
            "/api/generate",
            {
                "model": model,
                "stream": False,
                "keep_alive": "60s",
                "options": {"num_ctx": 512},
            },
        )

    def cancel_stream(self, model):
        self.transport.disconnect_after_output(
            "/api/generate",
            {
                "model": model,
                "prompt": STREAM_PROMPT,
                "stream": True,
                "keep_alive": "60s",
                "options": {"num_ctx": 512, "num_predict": 256},
            },
        )

    def unload(self, model):
        self.transport.request(
            "/api/generate", {"model": model, "stream": False, "keep_alive": 0}
        )


def observe_ollama(client, model, digest, report, cancel_stream=False):
    try:
        with client.transport.phase():
            entry = next(
                (item for item in client.installed() if item.get("name") == model),
                None,
            )
            if entry is None:
                raise ProbeFailure(
                    "selected model is not installed; no pull will be attempted"
                )
            if (
                entry.get("digest") != digest
                or entry.get("remote_host")
                or entry.get("remote_model")
                or model.endswith(":cloud")
            ):
                raise ProbeFailure(
                    "selected model digest/local identity is not approved"
                )
            if client.inventory():
                raise ProbeFailure(
                    "provider already has resident allocations; use an exclusive empty test window"
                )
            version = client.version()
            report["releaseState"] = "unconfirmed"
            client.preload(model)
            loaded = client.inventory()
            if (
                len(loaded) != 1
                or loaded[0].get("name") != model
                or loaded[0].get("digest") != digest
            ):
                raise ProbeFailure(
                    "preloaded model identity is uncertain; no name-only unload was attempted"
                )
            report["ownedHandle"] = {"model": model, "digest": digest}
            report["retentionObserved"] = {
                "expiresAt": loaded[0].get("expires_at"),
                "contextLength": loaded[0].get("context_length"),
                "providerReportedVramBytes": loaded[0].get("size_vram"),
            }
            if cancel_stream:
                if loaded[0].get("context_length") != 512:
                    raise ProbeFailure(
                        "effective Ollama context differs from the requested limit"
                    )
                observe_disconnect(lambda: client.cancel_stream(model), report)
    finally:
        if "ownedHandle" in report:
            with client.transport.phase(cleanup=True):
                current = client.inventory()
                if (
                    len(current) != 1
                    or current[0]["name"] != model
                    or current[0]["digest"] != digest
                ):
                    raise ProbeFailure(
                        "model identity changed; no name-only unload was attempted"
                    )
                record_release_request(report)
                client.unload(model)
                pause = threading.Event()
                while any(item.get("digest") == digest for item in client.inventory()):
                    pause.wait(0.05)
                report["releaseState"] = "confirmed"
    return {
        "observedDigest": digest,
        "retentionSecondsRequested": 60,
        "ownedAllocationReleased": True,
        "providerVersionReported": version,
    }


def instance_ids(models):
    return {item["id"] for model in models for item in model["loaded_instances"]}


def observe_lmstudio(client, model, report, cancel_stream=False):
    try:
        with client.transport.phase():
            before = client.inventory()
            if not any(entry.get("key") == model for entry in before):
                raise ProbeFailure(
                    "selected model is not installed; no download will be attempted"
                )
            if instance_ids(before):
                raise ProbeFailure(
                    "provider already has resident allocations; use an exclusive empty test window"
                )
            report["releaseState"] = "unconfirmed"
            loaded = client.load(model)
            handle = loaded.get("instance_id")
            if not isinstance(handle, str) or not handle:
                raise ProbeFailure(
                    "load returned no usable ownership handle; release is unconfirmed"
                )
            report["returnedHandle"] = handle
            selected = [entry for entry in client.inventory() if entry["key"] == model]
            if handle not in instance_ids(selected):
                raise ProbeFailure(
                    "load handle does not identify the selected model; no ambiguous unload was attempted"
                )
            report["ownedHandle"] = handle
            config = loaded.get("load_config")
            context = config.get("context_length") if isinstance(config, dict) else None
            report["effectiveContextTokens"] = context if type(context) is int else None
            if cancel_stream and report["effectiveContextTokens"] == 512:
                observe_disconnect(lambda: client.cancel_stream(handle), report)
    finally:
        if "ownedHandle" in report:
            with client.transport.phase(cleanup=True):
                if handle not in instance_ids(
                    entry for entry in client.inventory() if entry["key"] == model
                ):
                    raise ProbeFailure(
                        "instance identity changed; no ambiguous unload was attempted"
                    )
                record_release_request(report)
                client.unload(handle)
                pause = threading.Event()
                while handle in instance_ids(client.inventory()):
                    # A successful unload response is not proof of release.
                    pause.wait(0.05)
                report["releaseState"] = "confirmed"
    if report["effectiveContextTokens"] != 512:
        raise ProbeFailure(
            "effective LM Studio context is unqualified or differs from the requested limit"
        )
    return {"ownedAllocationReleased": True, "contextTokensRequested": 512}


def read_token(path):
    if path is None:
        return None
    try:
        resolved = path.resolve(strict=True)
        if resolved.is_relative_to("/nix/store"):
            raise ProbeFailure("credential must not be stored in the Nix store")
        fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
                raise ProbeFailure("credential must be a private regular file")
            raw = handle.read(4097)
        if len(raw) > 4096:
            raise ProbeFailure("credential exceeds the size limit")
        token = raw.decode("ascii").strip()
        if not token or "\n" in token or "\r" in token:
            raise ProbeFailure("credential must contain one nonempty token")
        return token
    except (OSError, UnicodeError) as error:
        raise ProbeFailure("credential reference is unavailable or invalid") from error


def observe_target(transport, provider, model, digest, report, cancel_stream=False):
    if provider == "lmstudio":
        result = observe_lmstudio(LMStudio(transport), model, report, cancel_stream)
    else:
        result = observe_ollama(Ollama(transport), model, digest, report, cancel_stream)
    report.update(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["lmstudio", "ollama"], required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--exclusive-test-window", action="store_true")
    parser.add_argument("--timeout-seconds", type=float, default=120)
    parser.add_argument("--expected-digest")
    parser.add_argument(
        "--replacement-model", help="observe a second model after verified release"
    )
    parser.add_argument(
        "--replacement-digest", help="approved digest for an Ollama replacement"
    )
    parser.add_argument("--token-file", type=Path)
    parser.add_argument(
        "--cancel-stream",
        action="store_true",
        help="close a bounded stream after output",
    )
    parser.add_argument(
        "--local-only-provider",
        action="store_true",
        help="operator confirms cloud features are disabled",
    )
    args = parser.parse_args()
    if not args.execute or not args.exclusive_test_window:
        parser.error("load/unload requires --execute and --exclusive-test-window")
    if not 0 < args.timeout_seconds <= 300:
        parser.error("timeout must be greater than zero and at most 300 seconds")
    if args.provider == "ollama" and (
        not args.expected_digest or not args.local_only_provider
    ):
        parser.error(
            "Ollama requires an approved digest and --local-only-provider confirmation"
        )
    if args.cancel_stream and args.replacement_model:
        parser.error("cancellation and replacement require separate observations")
    if args.replacement_model == args.model:
        parser.error("replacement must name a different installed model")
    if args.replacement_digest and (
        args.provider != "ollama" or not args.replacement_model
    ):
        parser.error("--replacement-digest requires an Ollama replacement model")
    if (
        args.replacement_model
        and args.provider == "ollama"
        and not args.replacement_digest
    ):
        parser.error("an Ollama replacement requires an approved digest")
    report = {
        "kind": "provider-api-observation",
        "provider": args.provider,
        "status": "FAIL",
        "nativeQualification": "pending",
        "model": args.model,
        "releaseState": "not-loaded",
    }
    replacement = None
    if args.replacement_model:
        replacement = {"model": args.replacement_model, "releaseState": "not-loaded"}
        report["replacement"] = replacement
    try:
        transport = Transport(args.url, args.timeout_seconds)
        with transport.phase():
            transport.token = read_token(args.token_file)
        observe_target(
            transport,
            args.provider,
            args.model,
            args.expected_digest,
            report,
            args.cancel_stream,
        )
        if replacement is not None:
            if report["releaseState"] != "confirmed":
                raise ProbeFailure("prior release not confirmed; replacement blocked")
            observe_target(
                transport,
                args.provider,
                args.replacement_model,
                args.replacement_digest,
                replacement,
            )
        report["status"] = "api-observation-passed-native-qualification-pending"
    except (ProbeFailure, KeyError, TypeError) as error:
        report["error"] = (
            str(error)
            if isinstance(error, ProbeFailure)
            else "unexpected provider inventory shape"
        )
    print(json.dumps(report, indent=2))
    return int(report["status"] == "FAIL")


if __name__ == "__main__":
    raise SystemExit(main())
