"""Owner command dispatch, also usable by a future authenticated controller."""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn

from .launcher import LlamactlObserver
from .profiles import Catalog, JsonObject, OwnerError, SCHEMA_VERSION
from .runtime import RuntimeGuard


PROFILE_COMMANDS = {
    "profile",
    "status",
    "diagnose",
    "check-feature",
    "start",
    "switch",
    "stop",
}
LIFECYCLE_COMMANDS = {"start", "switch", "stop"}


def error_envelope(error: OwnerError) -> JsonObject:
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": False,
        "error": {
            "code": error.code,
            "message": str(error),
            "retryable": error.retryable,
        },
    }


def dispatch(
    catalog: Catalog,
    command: str,
    selection: str | None = None,
    *,
    feature: str | None = None,
    observe: Callable[[str], str] | None = None,
    runtime: RuntimeGuard | None = None,
) -> JsonObject:
    """Dispatch owner commands. Only trusted owner setup may supply the runtime."""
    try:
        result = _dispatch(catalog, command, selection, feature, observe, runtime)
    except OwnerError as error:
        return error_envelope(error)
    return {"schema_version": SCHEMA_VERSION, "ok": True, "result": result}


def _dispatch(
    catalog: Catalog,
    command: str,
    selection: str | None,
    feature: str | None,
    observe: Callable[[str], str] | None,
    runtime: RuntimeGuard | None,
) -> JsonObject:
    if (command == "check-feature") != (feature is not None):
        raise OwnerError("invalid_request", "Specify a feature only for check-feature.")
    if observe is not None and command not in {"status", "diagnose"}:
        raise OwnerError(
            "invalid_request", "Observation is only available for status or diagnose."
        )
    if command in {"validate", "profiles", "providers"} and selection is None:
        if command == "profiles":
            return {"profiles": catalog.profiles()}
        if command == "providers":
            return {"providers": catalog.providers()}
        return {"valid": True}
    if command == "provider" and selection is not None:
        return {"provider": catalog.provider(selection)}
    if command not in PROFILE_COMMANDS or selection is None:
        raise OwnerError(
            "invalid_request",
            "Select a supported owner command and its required arguments.",
        )
    profile = catalog.resolve(selection)
    if feature is not None:
        profile.require_feature(feature)
        return {"profile_pin": profile.pin, "feature": feature, "supported": True}
    if command == "profile":
        return {"profile": catalog.describe(profile)}
    if command in LIFECYCLE_COMMANDS:
        if command != "stop":
            profile.require_launchable()
        if runtime is None:
            # Standalone inspection never opens a raw management write path.
            raise OwnerError(
                "admission_denied",
                "Lifecycle operations require the authoritative admission guard.",
            )
        if command == "stop":
            runtime.stop(profile.pin)
            return {"profile_pin": profile.pin, "state": "inactive"}
        allocation = (
            runtime.start(profile.pin)
            if command == "start"
            else runtime.switch(profile.pin)
        )
        return {"profile_pin": allocation.profile_pin, "state": "ready"}
    state = "unobserved"
    if observe is not None:
        if profile.launcher_instance_id is None:
            raise OwnerError(
                "unsupported_feature",
                "The selected binding has no launcher observation route.",
            )
        state = observe(profile.launcher_instance_id)
    result: JsonObject = {
        "profile_pin": profile.pin,
        "configured": True,
        "enabled": profile.enabled,
        "qualification": profile.tier,
        "launcher_state": state,
        "readiness": "unknown",
        "actual_execution": None,
    }
    if command == "diagnose":
        result["findings"] = [
            "launcher_state_is_not_model_readiness",
            "actual_execution_not_verified",
        ] + (["authoritative_admission_not_connected"] if runtime is None else [])
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse errors normally repeat arbitrary user arguments.
        raise OwnerError(
            "invalid_request", "Invalid arguments; use --help for command syntax."
        )


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="local-llm-owner",
        description="Validate and inspect an owner profile catalog.",
    )
    parser.add_argument("--catalog", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "profiles", "providers"):
        sub.add_parser(name)
    sub.add_parser("provider").add_argument("selection", metavar="PROVIDER")
    for name in sorted(PROFILE_COMMANDS):
        command = sub.add_parser(name)
        command.add_argument("selection", metavar="ALIAS_OR_PIN")
        if name == "check-feature":
            command.add_argument("feature")
        if name in {"status", "diagnose"}:
            command.add_argument(
                "--observe",
                action="store_true",
                help="read the trusted loopback launcher",
            )
    return parser


def _observe(instance_id: str) -> str:
    return LlamactlObserver(os.environ).state(instance_id)


def main(
    argv: Sequence[str] | None = None, *, runtime: RuntimeGuard | None = None
) -> int:
    try:
        args = _parser().parse_args(argv)
        result = dispatch(
            Catalog.read(args.catalog),
            args.command,
            getattr(args, "selection", None),
            feature=getattr(args, "feature", None),
            observe=_observe if getattr(args, "observe", False) else None,
            runtime=runtime,
        )
    except OwnerError as error:
        result = error_envelope(error)
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
