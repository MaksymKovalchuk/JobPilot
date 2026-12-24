"""Check every pin. Only the reviewed Pillow issue without a fix is non-blocking."""

import json
import re
import subprocess
import sys

from lock_hashes import LOCKS, ROOT, pins

PILLOW_IDS = {"CVE-2026-137940", "GHSA-rr9w-vmjp-9cg9"}


def evaluate(manifest, expected, dependencies, code):
    actual = {}
    blocked = False
    findings = 0
    for pkg in dependencies:
        name = re.sub(r"[-_.]+", "-", pkg["name"]).lower()
        if name in actual or pkg.get("skip_reason"):
            raise RuntimeError(f"{manifest}: duplicate or skipped package")
        actual[name] = pkg["version"]
        for item in pkg["vulns"]:
            findings += 1
            identifiers = {item["id"], *item.get("aliases", [])}
            reviewed = (
                manifest == "requirements.lock"
                and name == "pillow"
                and pkg["version"] == "13.0.0"
                and bool(identifiers & PILLOW_IDS)
                and item["fix_versions"] == []
            )
            level = "warning" if reviewed else "error"
            fixes = ", ".join(item["fix_versions"]) or "none listed"
            print(f"::{level} file={manifest}::{name} {pkg['version']} {item['id']} fixes: {fixes}")
            blocked |= not reviewed
    if actual != expected or code != int(bool(findings)):
        raise RuntimeError(f"{manifest}: incomplete or inconsistent audit")
    print(f"{manifest}: {len(actual)} pins checked, {findings} findings")
    return blocked


def audit(manifest):
    path = ROOT / manifest
    expected = pins(path)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--require-hashes",
            "--disable-pip",
            "--aliases",
            "on",
            "-r",
            str(path),
            "-f",
            "json",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode not in (0, 1) or not result.stdout:
        raise RuntimeError(f"{manifest}: audit did not complete")
    return evaluate(
        manifest, expected, json.loads(result.stdout)["dependencies"], result.returncode
    )


def main():
    failed = False
    for manifest in LOCKS:
        try:
            failed |= audit(manifest)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            print(f"::error file={manifest}::Audit incomplete ({type(exc).__name__})")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
