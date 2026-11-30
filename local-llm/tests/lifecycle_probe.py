"""Opt-in native llamactl qualification with weightless, isolated local fixtures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request


DEFAULT_OBSERVATION_SECONDS = 120


class ProbeFailure(RuntimeError):
    """An expected qualification observation could not be established."""


class ProbeResponseFailure(ProbeFailure):
    def __init__(self, status, message, *, detail=""):
        super().__init__(message)
        self.status = status
        self.detail = detail


def require(condition, message):
    if not condition:
        raise ProbeFailure(message)


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    pause = threading.Event()
    while True:
        try:
            result = predicate()
            if result:
                return result
        except (
            FileNotFoundError,
            urllib.error.URLError,
            ConnectionError,
            TimeoutError,
        ):
            pass
        if time.monotonic() >= deadline:
            raise ProbeFailure("condition deadline exceeded")
        pause.wait(0.05)


def reserve_ports(count=1):
    """Find unused loopback ports; callers must still handle a bind race."""
    for _attempt in range(50):
        first = 20000 + secrets.randbelow(35000 - count)
        sockets = []
        try:
            for port in range(first, first + count):
                sock = socket.socket()
                sockets.append(sock)
                sock.bind(("127.0.0.1", port))
            return first, first + count - 1
        except OSError:
            continue
        finally:
            for sock in sockets:
                sock.close()
    raise ProbeFailure("could not reserve a local port range")


def child_environment(root, config):
    # Do not inherit credentials, LLAMACTL overrides or user Python configuration.
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config-home"),
        "XDG_DATA_HOME": str(root / "data-home"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "LLAMACTL_CONFIG_PATH": str(config),
    }


def configuration(root, port, ports, key):
    fixture = Path(__file__).with_name("lifecycle_fixture.py").resolve()
    return {
        "server": {
            "host": "127.0.0.1",
            "port": port,
            "enable_swagger": False,
            "allowed_origins": ["http://127.0.0.1"],
            "max_request_body_mb": 1,
        },
        "data_dir": str(root / "data"),
        "database": {"path": str(root / "data" / "llamactl.db")},
        "instances": {
            "port_range": list(ports),
            "configs_dir": str(root / "instances"),
            "logs_dir": str(root / "logs"),
            "auto_create_dirs": True,
            "max_running_instances": 1,
            "enable_lru_eviction": True,
            "default_auto_restart": False,
            # In this release, timeout <= 0 also excludes an instance from LRU.
            "default_idle_timeout": 1,
            "default_on_demand_start": True,
            "on_demand_start_timeout": 20,
        },
        "auth": {
            "require_management_auth": True,
            "require_inference_auth": True,
            "management_keys": [key],
        },
        "backends": {
            "llama-cpp": {"cache_dir": str(root / "model-cache")},
            "custom": {
                "fixture": {
                    "command": sys.executable,
                    "health_path": "/health",
                    "args": [
                        "-I",
                        str(fixture),
                        "--state-dir",
                        str(root / "state"),
                        "--port",
                        "{port}",
                        "--model",
                        "{model}",
                    ],
                }
            },
        },
        "local_node": "main",
        "nodes": {"main": {}},
    }


class Sandbox:
    observation_deadline = None

    def __init__(self, binary):
        self.binary = binary
        self.root = Path(tempfile.mkdtemp(prefix="llamactl-qualification-"))
        first, last = reserve_ports(10)
        self.port = first
        self.backend_ports = (first + 1, last - 1)
        self.sentinel_port = last
        self.key = secrets.token_urlsafe(32)
        self.secrets = [self.key]
        self.process = None
        self.sentinel = None
        self.streams = []
        self.cleanup_errors = []
        self.log = (self.root / "launcher.log").open("ab")
        for name in ["data", "state", "sentinel"]:
            (self.root / name).mkdir(mode=0o700)
        self.config_path = self.root / "config.yaml"
        settings = configuration(self.root, self.port, self.backend_ports, self.key)
        self.config_path.write_text(json.dumps(settings))  # JSON is valid YAML.
        self.config_path.chmod(0o600)
        (self.root / ".env").touch(
            mode=0o600
        )  # Stop discovery before any user/system .env.
        self.environment = child_environment(self.root, self.config_path)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def operation_timeout(self, per_operation):
        if self.observation_deadline is None:
            return per_operation
        remaining = self.observation_deadline - time.monotonic()
        require(remaining > 0, "lifecycle observation deadline exceeded")
        return min(per_operation, remaining)

    def wait_for(self, predicate, timeout=15):
        return wait_for(predicate, timeout=self.operation_timeout(timeout))

    def api(
        self,
        method,
        path,
        body=None,
        *,
        key="management",
        expected=200,
        port=None,
        expect_json=True,
        timeout=10,
    ):
        token = self.key if key == "management" else key
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            f"http://127.0.0.1:{port or self.port}" + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
        )
        try:
            response = self.opener.open(
                request, timeout=self.operation_timeout(timeout)
            )
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status = response.status
            raw = response.read(1024 * 1024)
        try:
            payload = (
                (json.loads(raw) if raw else None)
                if expect_json
                else raw.decode("utf-8")
            )
        except ValueError as error:
            raise ProbeResponseFailure(
                status, f"non-JSON response for {method} {path} (HTTP {status})"
            ) from error
        if status != expected:
            detail = payload.get("error", {}) if isinstance(payload, dict) else {}
            message = (
                detail.get("message", "")
                if isinstance(detail, dict)
                else payload.get("details", detail)
            )
            if not isinstance(message, str):
                message = ""
            for secret in self.secrets:
                message = message.replace(secret, "<redacted>")
            message = message.replace(str(self.root), "<sandbox>")
            raise ProbeResponseFailure(
                status,
                f"{method} {path}: expected {expected}, received {status}: {message}",
                detail=message,
            )
        return payload

    def start(self):
        self.operation_timeout(1)
        require(
            self.process is None or self.process.poll() is not None,
            "launcher already running",
        )
        self.process = subprocess.Popen(
            [str(self.binary)],
            cwd=self.root,
            env=self.environment,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )

        def ready():
            require(self.process.poll() is None, "launcher exited before readiness")
            version = self.api("GET", "/api/v1/version", expect_json=False)
            require(
                version.startswith("Version: v0.23.1\n"), "unexpected endpoint version"
            )
            # A bind race must not redirect management writes to an existing
            # unauthenticated daemon. Only our random key may authorize access.
            self.api("GET", "/api/v1/instances", key=None, expected=401)
            return version

        self.wait_for(ready)

    def state(self, model, *, sentinel=False):
        directory = "sentinel" if sentinel else "state"
        return json.loads((self.root / directory / (model + ".json")).read_text())

    def create(self, name):
        return self.api(
            "POST",
            "/api/v1/instances/" + name,
            {
                "backend_type": "custom",
                "backend_options": {
                    "name": "fixture",
                    "model": name,
                    "host": "127.0.0.1",
                },
                "on_demand_start": True,
                "auto_restart": False,
                "idle_timeout": 1,
                "nodes": ["main"],
            },
            expected=201,
        )

    def inference_key(self, instances, *, can_start=True, can_evict=True):
        result = self.api(
            "POST",
            "/api/v1/auth/keys",
            {
                "name": "qualification-only",
                "permission_mode": "per_instance",
                "permissions": [
                    {
                        "instance_id": i["id"],
                        "can_start": can_start,
                        "can_evict": can_evict,
                    }
                    for i in instances
                ],
            },
            expected=201,
        )
        key = result["key"]
        self.secrets.append(key)
        return key

    def infer(self, name, key, *, expected=200):
        return self.api(
            "POST",
            "/v1/chat/completions",
            {
                "model": name,
                "messages": [{"role": "user", "content": "fixture"}],
                "max_tokens": 1,
                "stream": False,
            },
            key=key,
            expected=expected,
        )

    def observe_inference_race(self, names, key):
        barrier = threading.Barrier(len(names))

        def request_at_barrier(name):
            barrier.wait(timeout=self.operation_timeout(5))
            try:
                reply = self.infer(name, key)
                if not isinstance(reply, dict) or reply.get("model") != name:
                    raise ProbeResponseFailure(
                        200, "unexpected fixture inference response"
                    )
                return {"instance": name, "outcome": "completed", "httpStatus": 200}
            except ProbeResponseFailure as error:
                capacity_refused = (
                    error.status == 503
                    and error.detail
                    == "cannot start instance, maximum number of instances reached"
                )
                return {
                    "instance": name,
                    "outcome": "capacity-refused" if capacity_refused else "failed",
                    "httpStatus": error.status,
                    "details": str(error),
                }
            except (ProbeFailure, OSError, http.client.HTTPException) as error:
                return {
                    "instance": name,
                    "outcome": "failed",
                    "httpStatus": None,
                    "details": type(error).__name__,
                }

        def sample_running():
            return sum(
                item["name"] in names and item["status"] == "running"
                for item in self.api("GET", "/api/v1/instances")
            )

        maximum = 0
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            raced = [pool.submit(request_at_barrier, name) for name in names]
            pause = threading.Event()
            while not all(pending.done() for pending in raced):
                maximum = max(maximum, sample_running())
                pause.wait(0.02)
            outcomes = [pending.result() for pending in raced]
        # A completion can race the last in-flight sample.
        maximum = max(maximum, sample_running())
        return {
            "requestsAttempted": len(names),
            "outcomes": outcomes,
            "sampledMaximumRunning": maximum,
            "capacitySatisfiedInSamples": maximum <= 1,
            "measurement": "sampled controller-reported running status, not real weight allocation",
        }

    def stream(self, name, key):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=self.operation_timeout(10)
        )
        connection.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(
                {
                    "model": name,
                    "messages": [{"role": "user", "content": "fixture"}],
                    "stream": True,
                }
            ),
            {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        self.streams.append((response, connection))
        require(response.status == 200, "stream request rejected")
        require(
            response.readline().startswith(b"data: "), "stream did not yield an event"
        )
        return response, connection

    def close_streams(self):
        for response, connection in self.streams:
            response.close()
            connection.close()
        self.streams.clear()

    def start_sentinel(self):
        self.operation_timeout(1)
        port = self.sentinel_port
        (self.root / "sentinel" / "sentinel.ready").touch()
        self.sentinel = subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(Path(__file__).with_name("lifecycle_fixture.py").resolve()),
                "--state-dir",
                str(self.root / "sentinel"),
                "--port",
                str(port),
                "--model",
                "sentinel",
            ],
            cwd=self.root,
            env=self.environment,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        return self.wait_for(lambda: self.state("sentinel", sentinel=True))

    def cleanup_backends(self):
        # Crash-orphan cleanup uses each fixture's private capability and identity,
        # never a process-name search or a stale PID that could now belong to a user.
        for path in (self.root / "state").glob("*.json"):
            state = json.loads(path.read_text())
            if not state["running"]:
                continue
            try:
                observed = self.api(
                    "GET", "/fixture/state", key=None, port=state["port"], timeout=2
                )
                require(
                    observed["identity"] == state["identity"],
                    "fixture identity changed; no cleanup authority",
                )
                self.api(
                    "POST",
                    "/fixture/shutdown",
                    {"control_token": state["control_token"]},
                    key=None,
                    port=state["port"],
                    timeout=2,
                )
                self.wait_for(
                    lambda: not json.loads(path.read_text())["running"], timeout=3
                )
            except (OSError, urllib.error.URLError, ProbeFailure) as error:
                self.cleanup_errors.append(
                    type(error).__name__ + ": owned fixture release unconfirmed"
                )

    def stop_launcher(self):
        if self.process is not None and self.process.poll() is None:
            timeout = self.operation_timeout(40)
            self.process.terminate()
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
                self.cleanup_errors.append("launcher required forced termination")

    def close(self):
        self.close_streams()
        self.stop_launcher()
        self.cleanup_backends()
        if self.sentinel is not None and self.sentinel.poll() is None:
            self.sentinel.terminate()
            try:
                self.sentinel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.sentinel.kill()
                self.sentinel.wait(timeout=5)
                self.cleanup_errors.append("owned sentinel required forced termination")
        self.log.close()
        diagnostics = (self.root / "launcher.log").read_text(errors="replace")
        for secret in self.secrets:
            diagnostics = diagnostics.replace(secret, "<redacted>")
        diagnostics = diagnostics.replace(str(self.root), "<sandbox>").replace(
            str(Path.home()), "$HOME"
        )
        # Keep private ownership/capability records if release is uncertain.
        # Removing them would strand an orphan and prevent safe recovery.
        if not self.cleanup_errors:
            shutil.rmtree(self.root)
        return "\n".join(diagnostics.splitlines()[-15:])


def exercise(sandbox, checks, findings, scenarios):
    sentinel = sandbox.start_sentinel()
    sandbox.start()
    alpha, beta = sandbox.create("alpha"), sandbox.create("beta")
    all_key = sandbox.inference_key([alpha, beta])
    running_only = sandbox.inference_key([alpha], can_start=False, can_evict=False)
    no_evict = sandbox.inference_key([beta], can_evict=False)
    sandbox.api("GET", "/api/v1/instances", key=None, expected=401)
    sandbox.api("GET", "/api/v1/instances", key=secrets.token_urlsafe(32), expected=401)
    sandbox.api("GET", "/api/v1/instances", key=all_key, expected=401)
    sandbox.api("GET", "/v1/models", key=None, expected=401)
    sandbox.api("GET", "/v1/models", key=secrets.token_urlsafe(32), expected=401)
    sandbox.infer("alpha", running_only, expected=503)
    require(
        not (sandbox.root / "state" / "alpha.json").exists(),
        "running-only key launched a backend",
    )
    checks.append("management/inference separation and running-only permission")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(sandbox.infer, "alpha", all_key)
        sandbox.wait_for(lambda: sandbox.state("alpha"))
        require(not pending.done(), "inference completed before backend readiness")
        require(
            sandbox.state("alpha")["active"] == 0, "unready backend received inference"
        )
        (sandbox.root / "state" / "alpha.ready").touch()
        reply = pending.result(timeout=sandbox.operation_timeout(25))
    require(
        reply["model"] == "alpha" and reply["seen_model"] == "alpha",
        "incorrect custom model route",
    )
    checks.append("custom backend assigned port, target readiness and model routing")
    sandbox.api("POST", "/v1/messages", {"model": "alpha"}, key=all_key, expected=501)
    checks.append("unsupported protocol is passed through, not silently translated")
    sandbox.infer("beta", no_evict, expected=503)
    require(
        not (sandbox.root / "state" / "beta.json").exists(),
        "no-evict key exceeded capacity",
    )
    checks.append("no-evict key cannot start at configured capacity")
    (sandbox.root / "state" / "beta.ready").touch()
    sandbox.infer("beta", all_key)
    sandbox.wait_for(lambda: not sandbox.state("alpha")["running"])
    checks.append("automatic switch stops owned prior backend")
    sandbox.api("POST", "/api/v1/instances/beta/stop")
    barrier = threading.Barrier(2)

    def start_at_barrier(name):
        barrier.wait(timeout=sandbox.operation_timeout(5))
        return sandbox.api("POST", "/api/v1/instances/" + name + "/start")

    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = [pool.submit(start_at_barrier, name) for name in ["alpha", "beta"]]
        for pending in starts:
            pending.result(timeout=sandbox.operation_timeout(15))
    sandbox.wait_for(
        lambda: sandbox.state("alpha")["running"] and sandbox.state("beta")["running"]
    )
    running = sum(bool(sandbox.state(name)["running"]) for name in ["alpha", "beta"])
    scenarios["simultaneous_admin_starts"] = {
        "configuredCapacity": 1,
        "observedRunning": running,
        "policySatisfied": running <= 1,
    }
    checks.append(
        "simultaneous administrative starts investigated with weightless fixtures"
    )
    findings.append("management start bypasses max_running_instances=1")
    sandbox.api("POST", "/api/v1/instances/alpha/stop")
    sandbox.stream("beta", all_key)
    sandbox.wait_for(lambda: sandbox.state("beta")["active"] == 1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        switching = pool.submit(sandbox.infer, "alpha", all_key)
        sandbox.wait_for(
            lambda: (
                sandbox.api("GET", "/api/v1/instances/beta")["status"]
                == "shutting_down"
            )
        )
        waited = not switching.done() and sandbox.state("beta")["active"] == 1
        replacement_running = bool(sandbox.state("alpha")["running"])
        require(
            waited and not replacement_running,
            "replacement bypassed the active prior request",
        )
        sandbox.close_streams()
        switching.result(timeout=sandbox.operation_timeout(15))
    old = sandbox.state("beta")
    replacement = sandbox.state("alpha")
    ordered = not old["running"] and old["stopped_at"] <= replacement["started_at"]
    require(ordered, "replacement started before recorded owned fixture shutdown")
    prior_absent = False
    try:
        os.kill(old["pid"], 0)
    except ProcessLookupError:
        prior_absent = True
    require(prior_absent, "prior fixture process exit is not confirmed after switching")
    scenarios["busy_switch"] = {
        "strategy": "unobserved",
        "waitedWhilePriorActive": bool(waited),
        "replacementRunningBeforeClientClose": replacement_running,
        "priorShutdownRecordedBeforeReplacementStarted": bool(ordered),
        "priorProcessAbsentAfterSwitch": prior_absent,
    }
    checks.append(
        "busy switch waits while prior stream is held; shutdown and replacement order observed after client close"
    )
    sandbox.infer("beta", all_key)
    sandbox.stream("beta", all_key)
    sandbox.stream("beta", all_key)
    sandbox.wait_for(lambda: sandbox.state("beta")["active"] >= 2)
    findings.append(
        "launcher does not serialize concurrent generations for one instance"
    )
    sandbox.close_streams()
    sandbox.wait_for(
        lambda: (
            sandbox.state("beta")["active"] == 0
            and sandbox.state("beta")["cancelled"] >= 2
        )
    )
    checks.append("stream client disconnect reaches the fixture backend")
    sandbox.process.kill()  # Safe crash injection: no real models or GPUs in this test.
    sandbox.process.wait(timeout=sandbox.operation_timeout(5))
    beta_state = sandbox.state("beta")
    require(
        sandbox.api("GET", "/fixture/state", key=None, port=beta_state["port"])[
            "running"
        ],
        "crash orphan observation not established",
    )
    findings.append(
        "launcher crash can leave an owned backend alive; authoritative reconciliation required"
    )
    crashed_pid = sandbox.process.pid
    sandbox.start()
    restored_before_recovery = sandbox.api("GET", "/api/v1/instances")
    try:
        after_restart = sandbox.api(
            "GET", "/fixture/state", key=None, port=beta_state["port"]
        )
        orphan_after_restart = (
            after_restart["identity"] == beta_state["identity"]
            and after_restart["running"]
        )
    except (urllib.error.URLError, ConnectionError):
        orphan_after_restart = False
    scenarios["orphan_restart"] = {
        "orphanReachableBeforeRestart": True,
        "newControllerObserved": sandbox.process.pid != crashed_pid,
        "orphanReachableAfterRestart": bool(orphan_after_restart),
        "catalogNamesBeforeHarnessRecovery": sorted(
            item["name"] for item in restored_before_recovery
        ),
        "catalogRunningBeforeHarnessRecovery": sum(
            item["status"] == "running" for item in restored_before_recovery
        ),
        "harnessRecoveryAfterRestartObservation": False,
    }
    checks.append(
        "original orphan reachability checked after controller restart and before harness recovery"
    )
    sandbox.stop_launcher()
    sandbox.cleanup_backends()
    require(not sandbox.cleanup_errors, "fixture release after crash failed")
    scenarios["orphan_restart"]["harnessRecoveryAfterRestartObservation"] = True
    sandbox.start()
    restored = sandbox.api("GET", "/api/v1/instances")
    require(
        {i["name"] for i in restored} == {"alpha", "beta"},
        "instance configuration did not survive restart",
    )
    checks.append("configuration persistence after controlled orphan cleanup")
    alpha_options = sandbox.api("GET", "/api/v1/instances/alpha")["options"]
    alpha_options["auto_restart"] = True
    sandbox.api("PUT", "/api/v1/instances/alpha", alpha_options)
    sandbox.api("POST", "/api/v1/instances/alpha/start")
    prior_boot = sandbox.wait_for(
        lambda: sandbox.state("alpha") if sandbox.state("alpha")["running"] else None
    )
    sandbox.stop_launcher()
    sandbox.start()
    booted = sandbox.wait_for(
        lambda: (
            sandbox.state("alpha")
            if sandbox.state("alpha")["running"]
            and sandbox.state("alpha")["identity"] != prior_boot["identity"]
            else None
        )
    )
    scenarios["startup_autoload"] = {
        "backendStarted": bool(booted["running"]),
        "inferenceRequestsBeforeObservation": booted["requests"],
    }
    require(
        booted["requests"] == 0,
        "startup test accidentally used inference-triggered loading",
    )
    checks.append("configured startup autoload observed without an inference request")
    sandbox.api("POST", "/api/v1/instances/alpha/stop")
    alpha_options["auto_restart"] = False
    sandbox.api("PUT", "/api/v1/instances/alpha", alpha_options)
    sandbox.infer("beta", all_key)
    before_restart = sandbox.state("beta")
    sandbox.api("POST", "/api/v1/instances/beta/restart")
    after_restart = sandbox.wait_for(
        lambda: (
            sandbox.state("beta")
            if sandbox.state("beta")["identity"] != before_restart["identity"]
            else None
        )
    )
    restarted_reply = sandbox.infer("beta", all_key)
    scenarios["backend_restart"] = {
        "identityChanged": after_restart["identity"] != before_restart["identity"],
        "assignedPortPreserved": after_restart["port"] == before_restart["port"],
        "replyAfterRestart": restarted_reply["model"] == "beta",
    }
    checks.append("explicit backend restart API replaces the owned fixture identity")
    sandbox.api("POST", "/api/v1/instances/beta/stop")
    race_names = ["race-one", "race-two"]
    race_instances = [sandbox.create(name) for name in race_names]
    race_key = sandbox.inference_key(race_instances, can_evict=False)
    for name in race_names:
        (sandbox.root / "state" / (name + ".ready")).touch()
    race = sandbox.observe_inference_race(race_names, race_key)
    scenarios["simultaneous_on_demand_starts"] = race
    outcomes = {item["outcome"] for item in race["outcomes"]}
    require(
        "failed" not in outcomes,
        "automatic-start race encountered a non-capacity failure",
    )
    require("completed" in outcomes, "automatic-start race produced no usable fixture")
    if not race["capacitySatisfiedInSamples"]:
        findings.append(
            "simultaneous automatic starts exceeded configured capacity in sampled fixture observations"
        )
    checks.append("simultaneous non-evicting inference-triggered starts investigated")
    shutdown_targets = [
        name
        for name in race_names
        if (sandbox.root / "state" / (name + ".json")).exists()
    ]
    require(shutdown_targets, "no owned running fixture available for shutdown check")
    sandbox.stop_launcher()
    sandbox.wait_for(
        lambda: all(not sandbox.state(name)["running"] for name in shutdown_targets)
    )
    checks.append("graceful launcher shutdown stops its managed backend")
    require(sandbox.sentinel.poll() is None, "launcher stopped an unrelated fixture")
    require(
        sandbox.state("sentinel", sentinel=True)["identity"] == sentinel["identity"],
        "unrelated fixture changed",
    )
    checks.append(
        "unregistered sentinel preserved across starts, switches, crash and shutdown"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--llamactl",
        required=True,
        type=Path,
        help="already installed pinned v0.23.1 executable",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=DEFAULT_OBSERVATION_SECONDS,
        help="cooperative scenario deadline; cleanup has its own bounds",
    )
    args = parser.parse_args()
    if not math.isfinite(args.timeout_seconds) or args.timeout_seconds <= 0:
        parser.error("timeout must be a positive finite number of seconds")
    binary = args.llamactl.resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error(
            "launcher must already exist and be executable; this probe never installs it"
        )
    version = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    require(
        version.stdout.splitlines()[0] == "llamactl version: v0.23.1",
        "unexpected launcher release",
    )
    commit = next(
        (
            line.partition(":")[2].strip()
            for line in version.stdout.splitlines()
            if line.startswith("Commit hash:")
        ),
        "not-reported",
    )
    report = {
        "kind": "weightless-native-launcher-qualification",
        "platform": sys.platform,
        "release": "v0.23.1",
        "binaryCommitReported": commit,
        "modelsLoaded": False,
        "checks": [],
        "verifiedLimitations": [],
        "scenarios": {},
        "status": "FAIL",
        "finalMacQualification": "pending",
    }
    sandbox = Sandbox(binary)
    print(
        f"Private recovery directory (if retained): {sandbox.root}",
        file=sys.stderr,
        flush=True,
    )
    sandbox.observation_deadline = time.monotonic() + args.timeout_seconds
    try:
        exercise(
            sandbox,
            report["checks"],
            report["verifiedLimitations"],
            report["scenarios"],
        )
        report["status"] = "probe-passed-framework-decision-pending"
    except (
        ProbeFailure,
        OSError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
        threading.BrokenBarrierError,
        http.client.HTTPException,
    ) as error:
        report["status"] = "FAIL"
        if time.monotonic() >= sandbox.observation_deadline:
            report["error"] = "lifecycle observation deadline exceeded"
        else:
            report["error"] = type(error).__name__ + ": " + str(error)
    finally:
        # Cleanup has its own bounds and does not use the observation deadline.
        sandbox.observation_deadline = None
        diagnostic = sandbox.close()
        report["cleanupErrors"] = sandbox.cleanup_errors
        if sandbox.cleanup_errors:
            report["status"] = "FAIL"
            report["privateRecoveryDirectory"] = str(sandbox.root)
        if report["status"] == "FAIL":
            report["diagnostic"] = diagnostic
    print(json.dumps(report, indent=2))
    return int(report["status"] == "FAIL")


if __name__ == "__main__":
    raise SystemExit(main())
