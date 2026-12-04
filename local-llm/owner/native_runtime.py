"""Verify an independently approved read-only Darwin Python/SDK deployment.

The macOS kernel and dyld shared cache are the OS trust boundary. This verifies
reviewed user-space trees and their Mach-O load commands, not arbitrary code or
an untrusted administrator. No package metadata can grant runtime authority.
"""

import ctypes
import os
import re
import stat
import struct
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Protocol

from .process_probe import darwin_sysctl
from .profiles import MAX_JSON_BYTES, decode_json

_DIGEST = re.compile(r"[a-f0-9]{64}")
_CONTRACTS = {
    "reference/mlx-lm": "mlx-lm",
    "reference/mlx-vlm": "mlx-vlm",
    "lmstudio-vendor33/mlx-lm": "mlx-lm",
    "lmstudio-vendor33/mlx-vlm": "mlx-vlm",
}
_NATIVE_MAGICS = {
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xce",
    b"\xca\xfe\xba\xbe",
    b"\xca\xfe\xba\xbf",
    b"\xbe\xba\xfe\xca",
    b"\xbf\xba\xfe\xca",
}
_LOAD_DYLIB = {0xC, 0x80000018, 0x8000001F, 0x20, 0x80000023}
_MAX_ITEMS = 250_000
_MAX_BYTES = 2**40


class RuntimeHost(Protocol):
    """OS trust observations; never reconstruct them from deployment metadata."""

    def root_device(self, path: Path) -> int | None: ...
    def os_build(self) -> str | None: ...
    def system_image(self, path: Path) -> bool: ...
    def loaded_images(self) -> tuple[Path, ...] | None: ...


@lru_cache(maxsize=1)
def _cache_has_image():
    contains = ctypes.CDLL(None)._dyld_shared_cache_contains_path
    contains.argtypes = [ctypes.c_char_p]
    contains.restype = ctypes.c_bool
    return contains


@lru_cache(maxsize=1)
def _dyld_images():
    lib = ctypes.CDLL(None)
    count = lib._dyld_image_count
    count.argtypes = []
    count.restype = ctypes.c_uint
    name = lib._dyld_get_image_name
    name.argtypes = [ctypes.c_uint]
    name.restype = ctypes.c_char_p
    return count, name


class DarwinRuntimeHost:
    def loaded_images(self) -> tuple[Path, ...] | None:
        try:
            count, name = _dyld_images()
            size = count()
            if not 1 <= size <= 4096:
                return None
            snapshot = tuple(name(i) for i in range(size))
            if (
                count() != size
                or any(not item for item in snapshot)
                or snapshot != tuple(name(i) for i in range(size))
            ):
                return None
            return tuple(Path(os.fsdecode(item)) for item in snapshot)
        except (AttributeError, OSError, TypeError, ValueError):
            return None

    def root_device(self, path: Path) -> int | None:
        if os.getuid() != os.geteuid() or os.geteuid() == 0 or not _canonical(path):
            return None
        # Disk Arbitration can attach/eject user-owned images at /Volumes.
        if (
            path.is_relative_to(Path("/Volumes"))
            or not path.is_dir()
            or not os.statvfs(path).f_flag & os.ST_RDONLY
        ):
            return None
        for parent in (path, *path.parents):
            info = parent.lstat()
            if info.st_uid != 0 or info.st_mode & 0o022 or os.access(parent, os.W_OK):
                return None
        return path.stat().st_dev

    def os_build(self) -> str | None:
        if os.uname().machine != "arm64":
            return None
        value = darwin_sysctl(b"kern.osversion", 32)
        return value.rstrip(b"\0").decode("ascii") if value else None

    def system_image(self, path: Path) -> bool:
        try:
            return _cache_has_image()(os.fsencode(path)) is True
        except (AttributeError, OSError):
            return False


def _remaining(deadline: float) -> None:
    if monotonic() >= deadline:
        raise TimeoutError


def _canonical(path: Path) -> bool:
    return path.is_absolute() and path.resolve(strict=True) == path


@dataclass(frozen=True, slots=True)
class PinnedTree:
    path: str
    sha256: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.path, str)
            or not Path(self.path).is_absolute()
            or "\0" in self.path
            or not isinstance(self.sha256, str)
            or _DIGEST.fullmatch(self.sha256) is None
        ):
            raise ValueError("Invalid approved tree record.")


@dataclass(frozen=True, slots=True)
class NativeRuntime:
    contract: str
    python_version: str
    macos_build: str
    python: PinnedTree
    sdk: PinnedTree
    worker: PinnedTree
    interpreter_sha256: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.contract, str)
            or self.contract not in _CONTRACTS
            or re.fullmatch(r"3\.11\.[0-9]{1,3}", self.python_version) is None
            or re.fullmatch(r"[0-9]{2}[A-Z][0-9]{1,5}[a-z]?", self.macos_build) is None
            or _DIGEST.fullmatch(self.interpreter_sha256) is None
            or not all(
                isinstance(item, PinnedTree)
                for item in (self.python, self.sdk, self.worker)
            )
        ):
            raise ValueError("Invalid native runtime approval record.")
        roots = [Path(t.path) for t in (self.python, self.sdk, self.worker)]
        if any(
            a.is_relative_to(b)
            for i, a in enumerate(roots)
            for j, b in enumerate(roots)
            if i != j
        ):
            raise ValueError("Runtime roots must be distinct and non-nesting.")

    @property
    def kind(self) -> str:
        return _CONTRACTS[self.contract]

    @property
    def interpreter(self) -> Path:
        return Path(self.python.path) / "bin/python3.11"

    @property
    def stdlib(self) -> Path:
        return Path(self.python.path) / "lib/python3.11"

    @property
    def script(self) -> Path:
        return Path(self.worker.path) / "owner/native_entrypoint.py"

    @property
    def import_roots(self) -> tuple[str, ...]:
        return (
            str(self.stdlib),
            str(self.stdlib / "lib-dynload"),
            self.worker.path,
            self.sdk.path,
        )


def _closure(
    directory: Path,
    deadline: float,
    host: RuntimeHost,
    inspect: Callable[[Path, bytes, str], None] | None = None,
) -> str:
    _remaining(deadline)
    device = host.root_device(directory)
    if device is None or not _canonical(directory):
        raise ValueError("Tree is not on an approved read-only volume.")
    digest = sha256(b"t06-tree-v1\0")
    pending = [directory]
    count = 0
    total = 0
    while pending:
        _remaining(deadline)
        path = pending.pop()
        entry = path.lstat()
        count += 1
        if count > _MAX_ITEMS or entry.st_dev != device:
            raise ValueError("Tree inventory exceeded its bounds.")
        relative = os.fsencode(path.relative_to(directory))
        mode = stat.S_IMODE(entry.st_mode)
        digest.update(struct.pack(">II", len(relative), mode) + relative)
        if stat.S_ISDIR(entry.st_mode):
            digest.update(b"D")
            with os.scandir(path) as children:
                names = []
                for child in children:
                    if len(names) + count + len(pending) >= _MAX_ITEMS:
                        raise ValueError("Tree inventory exceeded its bounds.")
                    names.append(child.name)
            pending.extend(
                path / name for name in sorted(names, key=os.fsencode, reverse=True)
            )
            continue
        total += entry.st_size
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1 or total > _MAX_BYTES:
            raise ValueError("Tree contains an unsupported file or exceeds its bounds.")
        with os.fdopen(
            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as source:
            if os.fstat(source.fileno()) != entry:
                raise ValueError("Tree member changed before verification.")
            first = source.read(1024 * 1024)
            file_hash = sha256(first)
            size = len(first)
            while block := source.read(1024 * 1024):
                _remaining(deadline)
                size += len(block)
                if size > entry.st_size:
                    raise ValueError("Tree member changed size.")
                file_hash.update(block)
            if (
                size != entry.st_size
                or os.fstat(source.fileno()).st_mtime_ns != entry.st_mtime_ns
            ):
                raise ValueError("Tree member changed during verification.")
        if inspect is not None:
            inspect(path, first, file_hash.hexdigest())
        digest.update(b"F" + struct.pack(">Q", size) + file_hash.digest())
    _remaining(deadline)
    if host.root_device(directory) != device:
        raise ValueError("The approved volume changed during verification.")
    return digest.hexdigest()


def fingerprint_tree(directory: Path, deadline: float, *, host: RuntimeHost) -> str:
    """Return inventory evidence for review; do not generate approval records here."""
    return _closure(directory, deadline, host)


@dataclass(frozen=True, slots=True)
class _MachImage:
    kind: int
    install_name: str | None
    libraries: tuple[str, ...]
    rpaths: tuple[str, ...]


def _macho(data: bytes) -> _MachImage:
    # Deliberately support only thin, little-endian ARM64 products. Unknown formats
    # must be separately reviewed rather than assuming their load paths are safe.
    if len(data) < 32:
        raise ValueError
    magic, cpu, _, kind, count, size, _, _ = struct.unpack_from("<8I", data)
    if (
        magic != 0xFEEDFACF
        or cpu != 0x0100000C
        or kind not in (2, 6, 8)
        or 32 + size > len(data)
    ):
        raise ValueError
    libraries: list[str] = []
    rpaths: list[str] = []
    install_name = None
    cursor = 32
    for _ in range(count):
        if cursor + 8 > 32 + size:
            raise ValueError
        command, length = struct.unpack_from("<II", data, cursor)
        if length < 8 or length % 8 or cursor + length > 32 + size:
            raise ValueError
        if command in _LOAD_DYLIB or command in (0xD, 0xE, 0x8000001C):
            minimum = 24 if command in _LOAD_DYLIB or command == 0xD else 12
            if length <= minimum:
                raise ValueError
            offset = struct.unpack_from("<I", data, cursor + 8)[0]
            if not minimum <= offset < length:
                raise ValueError
            value, zero, _ = data[cursor + offset : cursor + length].partition(b"\0")
            text = value.decode("utf-8")
            if not zero or not text:
                raise ValueError
            if command == 0xE:
                if text != "/usr/lib/dyld":
                    raise ValueError
            elif command == 0xD:
                if kind != 6 or install_name is not None:
                    raise ValueError
                install_name = text
            else:
                (rpaths if command == 0x8000001C else libraries).append(text)
        elif command in (0x27, 0x6, 0x7, 0x9, 0x10, 0x12, 0x13, 0x14, 0x15):
            # LC_DYLD_ENVIRONMENT, obsolete fixed-VM images and sub-framework paths.
            raise ValueError
        cursor += length
    if cursor != 32 + size or (kind == 6 and install_name is None):
        raise ValueError
    return _MachImage(kind, install_name, tuple(libraries), tuple(rpaths))


_SYSTEM_ROOTS = tuple(
    map(
        Path,
        (
            "/usr/lib",
            "/System/Library/Frameworks",
            "/System/Library/PrivateFrameworks",
        ),
    )
)


def _system_path(path: Path) -> bool:
    return ".." not in path.parts and any(
        path.is_relative_to(root) for root in _SYSTEM_ROOTS
    )


def _expanded(value: str, image: Path, executable: Path) -> Path:
    for prefix, root in (
        ("@loader_path/", image.parent),
        ("@executable_path/", executable.parent),
    ):
        if value.startswith(prefix):
            suffix = Path(value[len(prefix) :])
            if suffix.is_absolute():
                raise ValueError
            return Path(os.path.normpath(root / suffix))
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ValueError
    return path


def _linked(
    images: dict[Path, _MachImage],
    runtime: NativeRuntime,
    host: RuntimeHost,
    deadline: float,
) -> bool:
    def known(path: Path) -> bool:
        image = images.get(path)
        return (image is not None and image.kind == 6) or (
            _system_path(path) and host.system_image(path) is True
        )

    def search_paths(image: Path) -> set[Path]:
        paths = {
            _expanded(value, image, runtime.interpreter)
            for value in images[image].rpaths
        }
        roots = (Path(runtime.python.path), Path(runtime.sdk.path))
        if any(
            not _system_path(path)
            and not any(path.is_relative_to(root) for root in roots)
            for path in paths
        ):
            raise ValueError
        return paths

    executable_paths = search_paths(runtime.interpreter)
    all_paths = {image: search_paths(image) for image in images}
    search_union = set().union(*all_paths.values())
    install_names = [
        info.install_name for info in images.values() if info.install_name is not None
    ]
    if len(search_union) > 256 or len(install_names) != len(set(install_names)):
        return False
    for image, info in images.items():
        _remaining(deadline)
        for name in info.libraries:
            if name.startswith("@rpath/"):
                tail = Path(name[len("@rpath/") :])
                if str(tail) == "." or tail.is_absolute() or ".." in tail.parts:
                    return False
                # Reject ambiguity even if a different loader-chain order could
                # resolve it. Require a candidate in this image or CPython's paths.
                local = all_paths[image] | executable_paths
                candidates = {
                    root / tail for root in search_union if known(root / tail)
                }
                if len(candidates) != 1 or not any(
                    root / tail in candidates for root in local
                ):
                    return False
            else:
                target = _expanded(name, image, runtime.interpreter)
                if not known(target):
                    return False
    return True


@dataclass(frozen=True, slots=True)
class ApprovedRuntime:
    interpreter: Path
    images: frozenset[Path]

    def allows_image(self, path: Path, host: RuntimeHost) -> bool:
        return path in self.images or (
            _system_path(path) and host.system_image(path) is True
        )

    def loaded(self, host: RuntimeHost) -> bool:
        snapshot = host.loaded_images()
        return bool(
            snapshot
            and snapshot[0] == self.interpreter
            and all(self.allows_image(path, host) for path in snapshot)
        )


def attest_runtime(
    runtime: NativeRuntime, deadline: float, *, host: RuntimeHost
) -> ApprovedRuntime | None:
    """Match a supplied approval: exact interpreter, standard library, SDK and worker closure."""
    try:
        if host.os_build() != runtime.macos_build:
            return None
        images: dict[Path, _MachImage] = {}
        from .native_vendor import LMSTUDIO_33_SOURCES

        sdk_hashes = (
            dict(LMSTUDIO_33_SOURCES)
            if runtime.contract.startswith("lmstudio-vendor33/")
            else {}
        )
        sdk_root = Path(runtime.sdk.path)
        interpreter_digest = None

        def inspect(path: Path, data: bytes, digest: str) -> None:
            nonlocal interpreter_digest
            if path == runtime.interpreter:
                interpreter_digest = digest
            if path.is_relative_to(sdk_root):
                key = path.relative_to(sdk_root).as_posix()
                if key in sdk_hashes and sdk_hashes.pop(key) != digest:
                    raise ValueError
            if (
                data[:4] in _NATIVE_MAGICS
                or path.suffix in (".so", ".dylib")
                or path == runtime.interpreter
            ):
                images[path] = _macho(data)

        for tree in (runtime.python, runtime.sdk, runtime.worker):
            if _closure(Path(tree.path), deadline, host, inspect) != tree.sha256:
                return None
        prefix = Path(runtime.python.path)
        if (
            not sdk_hashes
            and interpreter_digest == runtime.interpreter_sha256
            and runtime.interpreter in images
            and images[runtime.interpreter].kind == 2
            and os.access(runtime.interpreter, os.X_OK)
            and runtime.script.is_file()
            and (runtime.stdlib / "encodings/__init__.py").is_file()
            and (runtime.stdlib / "lib-dynload").is_dir()
            and not any(
                (prefix / p).exists()
                for p in ("pyvenv.cfg", "bin/pyvenv.cfg", "lib/python311.zip")
            )
            and (sdk_root / runtime.kind.replace("-", "_")).is_dir()
            and any(path.is_relative_to(sdk_root / "mlx") for path in images)
            and _linked(images, runtime, host, deadline)
        ):
            _remaining(deadline)
            return ApprovedRuntime(runtime.interpreter, frozenset(images))
    except TimeoutError:
        raise
    except (OSError, ValueError, struct.error):
        pass
    return None


def runtime_verified(
    runtime: NativeRuntime, deadline: float, *, host: RuntimeHost
) -> bool:
    """Pre-exec verification; never import or execute a candidate runtime here."""
    return attest_runtime(runtime, deadline, host=host) is not None


def model_verified(tree: PinnedTree, deadline: float, *, host: RuntimeHost) -> bool:
    """Accept only the approved local data-only, safetensors model tree."""
    root = Path(tree.path)
    weights = False

    def inspect(path: Path, data: bytes, digest: str) -> None:
        nonlocal weights
        if path.suffix not in {
            ".json",
            ".safetensors",
            ".model",
            ".jinja",
            ".txt",
            ".tiktoken",
            ".md",
        }:
            raise ValueError
        weights |= path.suffix == ".safetensors"

    try:
        if _closure(root, deadline, host, inspect) != tree.sha256 or not weights:
            return False
        with (root / "config.json").open("rb") as source:
            config = decode_json(source.read(MAX_JSON_BYTES + 1))
        _remaining(deadline)
        return isinstance(config, dict) and not config.get("auto_map")
    except TimeoutError:
        raise
    except (OSError, ValueError):
        return False
