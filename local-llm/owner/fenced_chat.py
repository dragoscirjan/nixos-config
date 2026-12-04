"""Client for the first-party native shim, not a generic OpenAI API assumption."""

import http.client
import json
from collections.abc import Callable, Generator
from hashlib import sha256

from .inference import LlamaCppChat
from .native_bridge import NATIVE_ERROR_STATUS, NATIVE_ERROR_TYPE
from .profiles import OwnerError, Profile
from .runtime import GenerationRequest


class FencedNativeChat(LlamaCppChat):
    """Share validated wire framing while requiring explicit native lease proof."""

    def verify_allocation(
        self, handle: str, deadline: float, *, verify: Callable[[], bool]
    ) -> None:
        row = self._json("GET", "/owner/ready", deadline, verify=verify)
        if (
            row != {"allocation": handle, "model": self.model_id, "ready": True}
            or not isinstance(row, dict)
            or row["ready"] is not True
        ):
            raise OwnerError("backend_failure", "Invalid native readiness evidence.")

    @staticmethod
    def _native_error(row: object, status: int | None = None) -> OwnerError:
        if (
            isinstance(row, dict)
            and set(row) == {"code", "retryable"}
            and isinstance(row["code"], str)
            and row["code"] in NATIVE_ERROR_STATUS
            and type(row["retryable"]) is bool
            and (status is None or status == NATIVE_ERROR_STATUS[row["code"]])
        ):
            return OwnerError(
                row["code"],
                "The native operation was rejected.",
                retryable=row["retryable"],
            )
        return OwnerError("backend_failure", "Invalid native error response.")

    def _raise_response_error(self, response: http.client.HTTPResponse) -> None:
        if response.getheader("Content-Type") == NATIVE_ERROR_TYPE:
            raise self._native_error(self._json_response(response), response.status)

    def _raise_stream_error(self, row: object, generation_id: str) -> None:
        if isinstance(row, dict) and "owner_error" in row:
            if (
                set(row) != {"id", "model", "owner_error"}
                or row["id"] != "chatcmpl-" + generation_id
                or row["model"] != self.model_id
            ):
                raise OwnerError("backend_failure", "Invalid native error response.")
            raise self._native_error(row["owner_error"])

    def generation_available(
        self, handle: str, deadline: float, *, verify: Callable[[], bool]
    ) -> bool:
        row = self._json("GET", "/owner/capacity", deadline, verify=verify)
        if (
            not isinstance(row, dict)
            or set(row) != {"allocation", "available"}
            or row["allocation"] != handle
            or type(row["available"]) is not bool
        ):
            raise OwnerError(
                "backend_failure", "Invalid native lease capacity evidence."
            )
        return row["available"]

    def _generation_headers(self, handle: str, generation_id: str) -> dict[str, str]:
        return {"X-Owner-Allocation": handle, "X-Owner-Generation": generation_id}

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
        *,
        verify: Callable[[], bool],
    ) -> Generator[bytes, None, None]:
        body = self._body(profile, request)
        self._json(
            "POST",
            "/owner/arm",
            deadline,
            json.dumps(
                {
                    "allocation": handle,
                    "generation": generation_id,
                    "sha256": sha256(body).hexdigest(),
                }
            ).encode(),
            verify=verify,
        )
        yield from super().generate(
            profile, handle, generation_id, request, cancelled, deadline, verify=verify
        )

    def cancel(
        self,
        handle: str,
        generation_id: str,
        deadline: float,
        *,
        verify: Callable[[], bool] | None = None,
    ) -> None:
        super().cancel(handle, generation_id, deadline)
        if verify is None:
            raise OwnerError(
                "backend_failure", "Native cancellation requires endpoint authority."
            )
        self._json(
            "POST",
            "/owner/cancel",
            deadline,
            json.dumps({"allocation": handle, "generation": generation_id}).encode(),
            verify=verify,
        )

    def idle(
        self,
        handle: str,
        generation_id: str | None,
        deadline: float,
        *,
        verify: Callable[[], bool],
    ) -> bool:
        if generation_id is None:
            return super().idle(handle, None, deadline, verify=verify)
        row = self._json(
            "POST",
            "/owner/status",
            deadline,
            json.dumps({"allocation": handle, "generation": generation_id}).encode(),
            verify=verify,
        )
        if (
            not isinstance(row, dict)
            or set(row) != {"allocation", "generation", "state", "worker_idle"}
            or row["allocation"] != handle
            or row["generation"] != generation_id
            or row["state"]
            not in ("unknown", "armed", "running", "closed", "uncertain")
            or type(row["worker_idle"]) is not bool
        ):
            raise OwnerError("backend_failure", "Invalid native lease evidence.")
        return row["state"] == "closed" and row["worker_idle"] is True
