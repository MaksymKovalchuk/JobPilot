"""Refresh reviewed pins from PyPI for macOS and the Linux audit runner. Never install packages here."""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ("requirements.lock", "requirements-quality.txt", "requirements-semantic.txt")
PIN = re.compile(r"([a-zA-Z0-9_.-]+)==([a-zA-Z0-9_.!+-]+)")
HASH = re.compile(r"--hash=sha256:([a-f0-9]{64})")


def pins(path, *, require_hashes=True):
    result = {}
    for line in path.read_text().replace("\\\n", " ").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        pin, *hashes = line.split()
        match = PIN.fullmatch(pin)
        if (
            not match
            or (require_hashes and not hashes)
            or any(not HASH.fullmatch(h) for h in hashes)
        ):
            raise ValueError(f"Invalid pin or hash in {path.name}")
        name = re.sub(r"[-_.]+", "-", match[1]).lower()
        if name in result:
            raise ValueError(f"Duplicate pin for {name}")
        result[name] = match[2]
    if not result:
        raise ValueError(f"Empty manifest {path.name}")
    return result


def hashes(pin):
    name, version, audit = pin
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urlopen(url, timeout=30) as response:  # nosec B310
        data = json.load(response)
    allowed = set()
    for item in data["urls"]:
        if item["yanked"] or item["packagetype"] != "bdist_wheel":
            continue
        filename = item["filename"]
        linux_audit = (
            audit
            and "manylinux" in filename
            and "x86_64" in filename
            and ("-cp313-cp313-" in filename or "-abi3-" in filename or "-py3-none-" in filename)
        )
        if not linux_audit and "macosx_" not in filename and not filename.endswith("-any.whl"):
            continue
        digest = item["digests"]["sha256"]
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Invalid SHA-256 digest")
        allowed.add("--hash=sha256:" + digest)
    if not allowed:
        raise ValueError(f"No macOS wheels for {name} {version}")
    return " \\\n    ".join([f"{name}=={version}", *sorted(allowed)])


def main():
    files = sys.argv[1:] or LOCKS
    if not set(files) <= set(LOCKS):
        raise SystemExit("Expected a JobPilot requirements file")
    manifests = {ROOT / f: pins(ROOT / f, require_hashes=False) for f in files}
    jobs = {
        path: [
            (name, version, path.name == "requirements-quality.txt")
            for name, version in sorted(deps.items())
        ]
        for path, deps in manifests.items()
    }
    unique = dict.fromkeys(p for pins_for_path in jobs.values() for p in pins_for_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        rendered = dict(zip(unique, pool.map(hashes, unique), strict=True))
    for path, deps in jobs.items():
        text = "\n".join(rendered[p] for p in deps) + "\n"
        path.write_text(text)
        print(path.name, len(deps), "pins")


if __name__ == "__main__":
    main()
