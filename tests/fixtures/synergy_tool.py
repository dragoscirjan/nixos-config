"""Stand-ins for system tools invoked by the Synergy shell installer."""

import json
import os
import shutil
import sys
from pathlib import Path


ROOT = Path(os.environ["FIXTURE"])
TOKEN = "eyJmaXh0dXJlIjowfQ.eyJndWVzdCI6dHJ1ZX0.c2lnbmF0dXJl"
ARTIFACT = b"fake vendor artifact"


def download(args):
    url = args[-1]
    filename = os.environ["FILENAME"]
    platform = os.environ["VENDOR_PLATFORM"]
    vendor = "https://symless.com/synergy"
    page = f"{vendor}/download/package/synergy-personal-v3/{platform}/{filename}"
    if url == page:
        print(json.dumps({"token": TOKEN}).replace('"', r"\""))
    elif url == f"{vendor}/api/download/{filename}":
        if "--data-urlencode" not in args or sys.stdin.read() != TOKEN:
            raise SystemExit("The artifact request did not use the guest token")
        output = Path(args[args.index("--output") + 1])
        output.write_bytes(ARTIFACT)
    else:
        raise SystemExit("Unexpected vendor URL")


def disk_image(args):
    if args[0] == "attach":
        if Path(args[1]).read_bytes() != ARTIFACT:
            raise SystemExit("No downloaded disk image")
        mount = Path(args[args.index("-mountpoint") + 1])
        shutil.copytree(ROOT / "vendor-app", mount / "Synergy.app")
    elif args[0] == "detach":
        shutil.rmtree(Path(args[1]) / "Synergy.app")
    else:
        raise SystemExit("Unexpected hdiutil action")


def copy_bundle(args):
    if os.environ.get("FAIL_COPY"):
        raise SystemExit("Copy failed")
    shutil.copytree(args[-2], args[-1])


REF = "app/com.symless.synergy/x86_64/master"
COMMIT = "a" * 64


def ostree(args):
    repo = Path(args[0].removeprefix("--repo="))
    if args[1] == "init":
        repo.mkdir()
    elif args[1:] == ["rev-parse", REF]:
        print((repo / "commit").read_text())
    else:
        raise SystemExit("Unexpected OSTree command")


def package_manager(tool, args):
    installed = ROOT / "installed"
    failure = os.getenv("FLATPAK_FAILURE")
    if tool == "flatpak" and args == ["info", "--system", "--show-commit", REF]:
        if not installed.exists():
            raise SystemExit(1)
        print(installed.read_text())
        return
    if Path(args[-1]).read_bytes() != ARTIFACT:
        raise SystemExit("No downloaded package")
    if tool == "flatpak":
        if args[0] == "build-import-bundle":
            if failure == "import":
                raise SystemExit("Invalid bundle")
            (Path(args[-2]) / "commit").write_text(COMMIT)
            return
        if failure == "install" or (
            installed.exists() and installed.read_text() == COMMIT
        ):
            raise SystemExit("Failed to install bundle: already installed")
        if failure != "wrong-commit":
            installed.write_text(COMMIT)
    with (ROOT / "transactions").open("a", encoding="utf-8") as transactions:
        transactions.write(json.dumps([tool, *args[:-1]]) + "\n")


def main():
    tool, *args = sys.argv[1:]
    if tool == "uname":
        print(os.environ["SYSTEM" if args == ["-s"] else "ARCH"])
    elif tool == "curl":
        download(args)
    elif tool == "hdiutil":
        disk_image(args)
    elif tool == "cp":
        copy_bundle(args)
    elif tool == "ostree":
        ostree(args)
    elif tool == "sudo":
        package_manager(args[0], args[1:])
    elif tool in {"apt-get", "rpm", "flatpak"}:
        package_manager(tool, args)
    else:
        raise SystemExit(f"Unexpected tool: {tool}")


if __name__ == "__main__":
    main()
