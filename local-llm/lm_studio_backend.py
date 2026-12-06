from __future__ import annotations

import http.client
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from backend_process import MAX_JSON, Cancellation, StartupError, backend_request

MODELS = "/api/v1/models"
UNLOAD_UNCONFIRMED = "LM Studio unload was not confirmed. Retry stop."


class LMStudioError(StartupError):
    pass


class LMStudioModelUnavailable(LMStudioError):
    pass


class LMStudioUnloadUnconfirmed(OSError):
    pass


@dataclass(frozen=True)
class LMStudioProfile:
    port: int
    model: str
    context_size: int
    token: str | None = field(default=None, repr=False)


def provider_json(
    profile: LMStudioProfile,
    path: str,
    cancel: Cancellation,
    *,
    data: dict[str, object] | None = None,
    timeout: float = 2,
) -> dict:
    body = json.dumps(data).encode() if data is not None else None
    try:
        with backend_request(
            profile.port, path, cancel, timeout=timeout, body=body, key=profile.token
        ) as reply:
            if reply.status in (401, 403):
                raise LMStudioError("LM Studio denied access to its API.")
            if reply.status != 200 or len(raw := reply.read(MAX_JSON + 1)) > MAX_JSON:
                raise LMStudioError("LM Studio did not complete the model operation.")
        value = json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
        cancel.check()
        raise LMStudioError(
            "Cannot use LM Studio's native v1 API at the configured port."
        ) from exc
    if not isinstance(value, dict):
        raise LMStudioError("Invalid LM Studio response.")
    return value


def context_length(config: object) -> int | None:
    context = config.get("context_length") if isinstance(config, dict) else None
    return context if type(context) is int and context > 0 else None


def inventory(
    profile: LMStudioProfile, cancel: Cancellation
) -> tuple[set[str], dict[str, tuple[str, int | None]]]:
    models = provider_json(profile, MODELS, cancel).get("models")
    invalid = "Invalid LM Studio model inventory."
    if not isinstance(models, list):
        raise LMStudioError(invalid)
    chat_models: set[str] = set()
    instances: dict[str, tuple[str, int | None]] = {}
    for model in models:
        if (
            not isinstance(model, dict)
            or not isinstance(key := model.get("key"), str)
            or not isinstance(loaded := model.get("loaded_instances"), list)
        ):
            raise LMStudioError(invalid)
        if model.get("type") == "llm":
            chat_models.add(key)
        for item in loaded:
            if (
                not isinstance(item, dict)
                or not isinstance(handle := item.get("id"), str)
                or not handle
                or handle in instances
            ):
                raise LMStudioError(invalid)
            instances[handle] = (key, context_length(item.get("config")))
    return chat_models, instances


@dataclass(frozen=True)
class LMStudioSession:
    name: str
    profile: LMStudioProfile
    instance_id: str
    loaded_context: int | None

    def ready(self, instances: dict[str, tuple[str, int | None]]) -> bool:
        return self.loaded_context == self.profile.context_size and instances.get(
            self.instance_id
        ) == (self.profile.model, self.loaded_context)

    @contextmanager
    def request(
        self, path: str, cancel: Cancellation, *, timeout: float, body: bytes
    ) -> Iterator[http.client.HTTPResponse]:
        data = json.loads(body)
        data["model"] = self.instance_id
        with backend_request(
            self.profile.port,
            path,
            cancel,
            timeout=timeout,
            body=json.dumps(data).encode(),
            key=self.profile.token,
        ) as reply:
            yield reply


class LMStudioBackend:
    def __init__(self) -> None:
        self.session: LMStudioSession | None = None
        self.unload_pending = False

    def start(
        self, name: str, profile: LMStudioProfile, cancel: Cancellation
    ) -> LMStudioSession:
        if self.unload_pending:
            raise LMStudioUnloadUnconfirmed(UNLOAD_UNCONFIRMED)
        if self.session is not None and self.session.name != name:
            self.stop()
        models, instances = inventory(profile, cancel)
        if profile.model not in models:
            raise LMStudioModelUnavailable(
                "The configured LM Studio chat model is not installed."
            )
        if self.session is not None:
            if self.session.ready(instances):
                return self.session
            self.stop()
            models, instances = inventory(profile, cancel)
            if profile.model not in models:
                raise LMStudioModelUnavailable(
                    "The configured LM Studio chat model is not installed."
                )
        if any(key == profile.model for key, _ in instances.values()):
            raise LMStudioError(
                "The configured LM Studio model is already loaded outside this server."
            )
        loaded = provider_json(
            profile,
            f"{MODELS}/load",
            cancel,
            data={
                "model": profile.model,
                "context_length": profile.context_size,
                "echo_load_config": True,
            },
            timeout=180,
        )
        handle = loaded.get("instance_id")
        if (
            loaded.get("status") != "loaded"
            or loaded.get("type") != "llm"
            or not isinstance(handle, str)
            or not handle
            or handle in instances
        ):
            raise LMStudioError(
                "LM Studio did not return a newly loaded chat instance."
            )
        # Record the returned handle before another request can fail or be cancelled.
        context = context_length(loaded.get("load_config"))
        session = self.session = LMStudioSession(name, profile, handle, context)
        _, current = inventory(profile, cancel)
        if not session.ready(current):
            if context is not None and current.get(handle) == (profile.model, context):
                self.stop()
            raise LMStudioError(
                "LM Studio did not report the requested instance and context ready."
            )
        return session

    def stop(self) -> None:
        session = self.session
        if session is None:
            return
        self.unload_pending = True
        cancel = Cancellation()
        profile, handle = session.profile, session.instance_id
        try:
            _, instances = inventory(profile, cancel)
            recorded = instances.get(handle)
            if recorded is not None and recorded[0] == profile.model:
                if (
                    session.loaded_context is None
                    or recorded[1] != session.loaded_context
                ):
                    raise LMStudioUnloadUnconfirmed(
                        "LM Studio instance changed or could not be verified. "
                        "Check the target model in LM Studio before retrying stop."
                    )
                provider_json(
                    profile, f"{MODELS}/unload", cancel, data={"instance_id": handle}
                )
                _, instances = inventory(profile, cancel)
                if handle in instances and instances[handle][0] == profile.model:
                    raise LMStudioError("The instance is still loaded.")
        except LMStudioError as exc:
            raise LMStudioUnloadUnconfirmed(UNLOAD_UNCONFIRMED) from exc
        self.session = None
        self.unload_pending = False
