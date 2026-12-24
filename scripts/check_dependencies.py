"""Block unknown findings and any finding with an available fix."""

import json
import subprocess
import sys


def main() -> int:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "-r",
            "requirements.lock",
            "--no-deps",
            "--disable-pip",
            "-f",
            "json",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1) or not result.stdout:
        raise RuntimeError("Audit did not complete")
    findings = 0
    blocked = False
    for pkg in json.loads(result.stdout)["dependencies"]:
        if pkg.get("skip_reason"):
            raise RuntimeError("Incomplete audit")
        for item in pkg["vulns"]:
            findings += 1
            reviewed = (
                pkg["name"].lower() == "pillow"
                and pkg["version"] == "13.0.0"
                and item["id"] == "CVE-2026-137940"
                and not item["fix_versions"]
            )
            level = "warning" if reviewed else "error"
            print(f"::{level}::{pkg['name']} {pkg['version']} {item['id']}")
            blocked |= not reviewed
    return int(blocked or (result.returncode and not findings))


if __name__ == "__main__":
    raise SystemExit(main())
