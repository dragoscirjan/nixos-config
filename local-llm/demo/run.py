#!/usr/bin/env python3
"""Run the Local LLM server with a private chat page and an optional LAN API."""

import argparse
import ipaddress
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


DEMO = Path(__file__).resolve().parent
PRIVATE_LAN_RANGES = tuple(ipaddress.IPv4Network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


def port(value):
    number = int(value)
    if not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return str(number)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="existing Local LLM models JSON")
    parser.add_argument("--tls-cert", type=Path, required=True, help="PEM server certificate (and intermediates, if any)")
    parser.add_argument("--tls-key", type=Path, required=True, help="PEM server private key")
    parser.add_argument("--api-key-file", type=Path, required=True, help="new private file for this start's bearer key")
    parser.add_argument("--chat-model", required=True, help="configured alias to use in the local browser chat")
    parser.add_argument("--chat-port", type=port, default="3000")
    parser.add_argument("--gateway-port", type=port, default="8443")
    parser.add_argument("--lan-address", type=ipaddress.IPv4Address)
    parser.add_argument("--lan-subnet", type=ipaddress.IPv4Network)
    options = parser.parse_args()
    if (options.lan_address is None) != (options.lan_subnet is None):
        parser.error("--lan-address and --lan-subnet must be specified together")
    if options.lan_address is not None and (
        options.lan_address not in options.lan_subnet
        or not any(options.lan_subnet.subnet_of(network) for network in PRIVATE_LAN_RANGES)
    ):
        parser.error("LAN address must be in the specified private IPv4 subnet")
    if options.api_key_file.exists() or options.api_key_file.is_symlink():
        parser.error("API key file already exists; choose an unused path")
    return options


def read_ready(process, label, stopped):
    deadline = time.monotonic() + 10
    while not stopped.is_set() and time.monotonic() < deadline:
        if select.select([process.stdout], [], [], 0.1)[0]:
            line = process.stdout.readline()
            if not line:
                break
            return json.loads(line)
    raise RuntimeError(f"{label} stopped or did not publish its address")


def run(options, node):
    config = json.loads(options.config.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("models"), dict) or options.chat_model not in config["models"]:
        raise ValueError("The chat model must match an alias in the config's models object")
    config["port"] = 0  # The unauthenticated backend API is always on an ephemeral loopback port.
    env = {
        key: value for key, value in os.environ.items()
        if key not in {
            "NODE_OPTIONS", "NODE_USE_ENV_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
            "http_proxy", "https_proxy", "all_proxy",
        }
    }
    env.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    children = []

    def start(args, label):
        process = subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env, start_new_session=True)
        children.append(process)
        return read_ready(process, label, stopped)

    with tempfile.TemporaryDirectory(prefix="local-llm-demo-") as runtime:
        runtime_config = Path(runtime) / "models.json"
        runtime_config.write_text(json.dumps(config), encoding="utf-8")
        try:
            core = start([sys.executable, "-B", str(DEMO.parent / "server.py"), "serve", str(runtime_config)], "Local LLM")
            gateway_args = [node, str(DEMO / "gateway.js"), core["url"], str(options.api_key_file.absolute()),
                            str(options.tls_cert), str(options.tls_key), options.gateway_port]
            if options.lan_address is not None:
                gateway_args.extend((str(options.lan_address), str(options.lan_subnet)))
            gateway = start(gateway_args, "API gateway")
            chat = start([node, str(DEMO / "chat.js"), core["url"], options.chat_model, options.chat_port], "Browser chat")
            lan_url = f"https://{options.lan_address}:{gateway['lanPort']}/v1" if gateway["lanPort"] is not None else None
            print(json.dumps({
                "lanApi": lan_url,
                "loopbackApi": f"https://127.0.0.1:{gateway['loopbackPort']}/v1",
                "chat": chat["url"],
                "apiKeyFile": str(options.api_key_file.absolute()),
                "controlSocket": core["controlSocket"],
            }), flush=True)
            while not stopped.wait(0.25):
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("A demo process exited; stopping the other demo processes")
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.terminate()
            for child in reversed(children):
                try:
                    child.communicate(timeout=45)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError(f"Could not confirm shutdown of owned process {child.pid}") from exc


def main():
    options = parse_args()
    node = shutil.which("node")
    if node is None:
        raise SystemExit("Node.js is required")
    try:
        run(options, node)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
