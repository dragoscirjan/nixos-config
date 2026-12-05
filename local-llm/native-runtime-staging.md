# Stage a weightless MLX-LM runtime on macOS

**Parked experiment.** The [current server scope](server-scope.md) does not require an immutable runtime. [Issue #42](https://github.com/dragoscirjan/nixos-config/issues/42) now tracks serving an MLX model through the server using normal backend operations. This historical procedure staged the guarded candidate without starting LM Studio, executing the candidate interpreter, or copying or loading model weights. It covers the `lmstudio-vendor33/mlx-lm` text contract only. The [runtime verifier](owner/native_runtime.py) remains the authority for immutable roots and native dependencies. A staging result does not authorize a launch.

## Prepare a private candidate

Use the reviewed local CPython `cpython3.11-mac-arm64@10` and SDK `app-mlx-generate-mac26-arm64@33` as inputs, not the SDK selected by LM Studio at startup. The distribution labels for this input are CPython `3.11.9`, MLX-LM `0.31.3`, MLX and MLX-Metal `0.32.0`, and NumPy `2.1.3`. Labels and the six [pinned SDK files](owner/native_vendor.py) do not establish provenance for the rest of the closure. Record the source for every artifact and independently review the inputs before granting runtime authority. The [locked T02 MLX package](qualification.md) disables Metal; it is not a substitute for this runtime.

Make a new private scratch directory. Keep these trees separate and non-nesting:

| Tree | What to copy |
|---|---|
| `python` | The standalone `bin/python3.11`, `lib/libpython3.11.dylib`, and `lib/python3.11` standard library, including `encodings` and `lib-dynload`. Omit the prefix's `site-packages`. Do not copy the SDK virtual environment, its Python symlinks, or `pyvenv.cfg`. |
| `sdk` | The `@33` `lib/python3.11/site-packages`, excluding `torchvision` and its distribution metadata for this text-only candidate. Copy NumPy `2.1.3` and its distribution metadata from the standalone interpreter's bundled site directory into this tree, including NumPy's `.dylibs`. It is a declared MLX-LM dependency and was absent from the SDK tree. Do not copy the rest of the interpreter's site directory or add it to the worker's import path. |
| `worker` | `owner/native_entrypoint.py`, `owner/__init__.py`, and the reviewed first-party modules reached by the worker's imports. Use the same reviewed repository revision for all files. |

Exclude generated `__pycache__` directories and `.pyc` files. Reject unexpected symlinks, hard links and special files. Do not follow a link to fill a missing member. Do not overlay a running provider or modify vendor originals. A future loaded-image and import check must still establish that the text route does not need any omitted package.

## Normalize the inspected binaries

First inspect the copied Mach-O load commands and record the input hashes. Make these changes only if the expected old command or architecture is present. Stop if the inputs differ; do not generalize this list into an automatic rewrite of unknown binaries.

| Copied file(s), relative to `sdk` | Change and precondition |
|---|---|
| `ada92cb5d92a588d1b93__mypyc.cpython-311-darwin.so`, `charset_normalizer/cd.cpython-311-darwin.so`, `charset_normalizer/md.cpython-311-darwin.so`, `google/_upb/_message.abi3.so`, `numpy/.dylibs/libgcc_s.1.1.dylib` | Use `lipo -thin arm64` to a new file, then replace only the staging copy. Confirm the original contains that slice and the result is thin ARM64. |
| `mlx/lib/libmlx.dylib` | With `install_name_tool -change`, replace `@rpath/libjaccl.dylib` with `@loader_path/libjaccl.dylib`. The exact sibling library must exist. Neither this image nor CPython supplied a local search path for the inherited `@rpath` load. |
| `PIL/.dylibs/libjpeg.62.4.0.dylib` | With `install_name_tool -delete_rpath`, remove its one non-system absolute search path after confirming all its declared libraries are system libraries. |
| `numpy/.dylibs/libquadmath.0.dylib` | Remove the bare `@loader_path` search entry only when `@loader_path/` is also present. The latter preserves the directory and is supported by the verifier. |

Check every resulting image with the existing Mach-O parser and link rules. For this staging pass each changed copy was ad-hoc signed with `codesign --force --sign -` and passed `codesign --verify --strict`. An ad-hoc signature is not vendor provenance. Review the transformations and record before/after hashes separately; do not treat a newly calculated digest as authorization. Preserve the six reviewed SDK source files unchanged.

## Verify the mounted candidate before considering a model

1. Have the administrator place the reviewed trees under a canonical, root-controlled read-only mount, not under `/Volumes`. The mount path and its ancestors must be root-owned and not writable by the controller; the controller must remain non-root. Keep private state and credentials outside the image. A user-owned scratch tree, `chmod` on a writable volume, or the current Nix store does not meet the mount requirement.
2. Inventory the final trees and file modes with `fingerprint_tree`. Independently compare the reviewed inputs, exact transformation records, interpreter digest, and final tree digests. Record the exact CPython patch version, macOS build, SDK contract and all three trees in a reviewed `NativeRuntime` record. Tree digests include relative paths, modes, sizes and content; calculate them on the final layout. Keep host paths and any approval record out of the repository.
3. Run `attest_runtime` from the trusted controller against that supplied record with `DarwinRuntimeHost`. This hashes the mounted trees and checks the interpreter, supported Mach-O commands, and exact library resolution. It does not import candidate packages, run the candidate Python, or require a model tree. A false result or timeout is a blocker; keep the verifier and import restrictions unchanged.
4. Only after mounted attestation passes, seek separate approval to verify and stage the GLM shard contents and template against a trusted release. Qualify runtime imports, Metal, and then readiness, streaming, cancellation and release with the exact guarded tuple. Do not start the LM Studio app as part of this procedure.

## Observed weightless staging result

On ARM64 macOS build `25F71`, using the worker from merged PR #41 (`e9a59aa8c896`), the private stage contained 797 CPython files, 7,275 SDK files and 11 first-party worker files. Eight Mach-O copies changed. The required `libmlx.dylib` input SHA-256 was `60479630b27b31acc5caac10f4dbc726c789524594bf3463939369c258ae4435`; this staged output SHA-256 was `82b9b5dd967aae3d2b5a19a1b4c5d371e6d5da419d2e4da2b1e8d849abfabde2`. These identify the observed files, not approved deployment pins.

| Check | Result |
|---|---|
| Existing Mach-O parser and static linkage check, with the host dyld shared cache | **Passed** for 71 staged native images. All six pinned vendor SDK source digests still matched. This did not observe a running process or its loaded images. |
| `DarwinRuntimeHost.root_device` on all three scratch roots | **Rejected**, as expected for the writable private stage. This is not a passed runtime attestation. |
| Root-controlled read-only mount and full `attest_runtime` | **Not run.** This session had no noninteractive administrator access for the mount. |
| Candidate execution or model validation | **Not run.** No GLM weights were copied, hashed as a model tree, or loaded. No provider, SDK or candidate interpreter was started. |

The next gate is a real mounted attestation with an independently reviewed record, not another model-load attempt. This evidence does not close #42 or qualify MLX-LM, MLX-VLM or oMLX for issue #21.
