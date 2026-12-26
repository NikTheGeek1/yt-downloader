"""Publish a new, committed version after local checks and Windows smoke tests."""

import argparse
import base64
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from downloader import __version__, updates  # noqa: E402

REPO = "NikTheGeek1/yt-downloader"
TAG = f"v{__version__}"


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def gh(*args):
    return output("gh", *args, "--repo", REPO)


def workflow(filename, **inputs):
    flags = [opt for key, value in inputs.items() for opt in ("-f", f"{key}={value}")]
    url = gh("workflow", "run", filename, "--ref", "main", *flags)
    print(url, flush=True)
    match = re.search(r"/actions/runs/(\d+)", url)
    if not match:
        raise RuntimeError("Check workflow status on GitHub before proceeding")
    subprocess.run(
        ["gh", "run", "watch", match[1], "--exit-status", "--interval", "10", "--repo", REPO],
        check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--publish", action="store_true", help="Make the tested draft public and check OTA"
    )
    args = parser.parse_args()
    head = output("git", "rev-parse", "HEAD")
    if (
        output("git", "status", "--porcelain")
        or head != output("git", "ls-remote", "origin", "refs/heads/main").split()[0]
    ):
        raise RuntimeError("Commit your changes and push main before releasing")
    latest = gh("release", "view", "--json", "tagName", "--jq", ".tagName")
    if updates.version(__version__) <= updates.version(latest.removeprefix("v")):
        raise RuntimeError(f"Choose a higher version than {latest} in downloader/__init__.py")
    subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT, check=True)
    subprocess.run([sys.executable, "packaging/build.py"], cwd=ROOT, check=True)
    data = (ROOT / "dist/latest.json").read_bytes()
    signed = updates.verify(data)
    print(
        gh(
            "release",
            "create",
            TAG,
            "--draft",
            "--target",
            head,
            "--generate-notes",
            "--title",
            f"YT Downloader {__version__}",
        )
    )
    workflow("package.yml", manifest=base64.b64encode(data).decode())
    assets = json.loads(gh("release", "view", TAG, "--json", "assets"))["assets"]
    hashes = {asset["name"]: asset["digest"] for asset in assets}
    for name in ("app", "runtime"):
        if hashes[name + ".zip"] != "sha256:" + signed[name]["sha256"]:
            raise RuntimeError(f"Unexpected {name} digest")
    workflow("windows.yml", tag=TAG)
    if args.publish:
        print(gh("release", "edit", TAG, "--draft=false", "--latest"))
        workflow("windows.yml", tag=TAG, live="true")
    else:
        print(
            "Draft verified. Publish when ready with", f"gh release edit {TAG} --draft=false --latest"
        )


if __name__ == "__main__":
    main()
