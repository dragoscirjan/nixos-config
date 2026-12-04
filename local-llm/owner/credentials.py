"""Header-only inference credentials; never persist or report credential bytes."""

import os
import re
import stat
from pathlib import Path
from time import monotonic

from .profiles import OwnerError


def bearer_headers(token: str | None) -> dict[str, str]:
    if token is None:
        return {}
    if (
        not isinstance(token, str)
        or re.fullmatch(r"[A-Za-z0-9._~+/-]{1,512}={0,2}", token) is None
    ):
        raise OwnerError("unauthenticated", "Provide a valid inference credential.")
    return {"Authorization": "Bearer " + token}


def read_private_inference_key(path: str, deadline: float) -> str:
    """One nonempty ASCII bearer key, optionally LF-terminated, outside source.

    Require a private same-user file and parent. Ancestors cannot be symlinks or
    writable by other users, except root-owned sticky directories such as /tmp.
    Do not silently accept the empty/comment-only files that disable native auth.
    """

    def before() -> None:
        if monotonic() >= deadline:
            raise TimeoutError

    try:
        before()
        if not isinstance(path, str) or len(path) > 4096:
            raise ValueError
        key_path = Path(path)
        if not key_path.is_absolute() or str(key_path.resolve(strict=True)) != path:
            raise ValueError
        for index, parent in enumerate(key_path.parents):
            before()
            info = parent.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in (0, os.geteuid())
                or (
                    index == 0 and (info.st_uid != os.geteuid() or info.st_mode & 0o077)
                )
                or (
                    info.st_mode & 0o022
                    and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
                )
            ):
                raise ValueError
        fd = os.open(key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
                or not 1 <= info.st_size <= 515
            ):
                raise ValueError
            data = source.read(516)
            after = os.fstat(source.fileno())
            if (
                len(data) != info.st_size
                or after.st_mtime_ns != info.st_mtime_ns
                or after.st_ctime_ns != info.st_ctime_ns
            ):
                raise ValueError
        before()
        key = data.decode("ascii").removesuffix("\n")
        bearer_headers(key)
        return key
    except TimeoutError:
        raise
    except (OSError, ValueError, UnicodeError):
        raise OwnerError(
            "unauthenticated", "The private inference credential could not be verified."
        ) from None
