"""Offline checks for locked installs and the narrow, temporary Pillow exception."""

import importlib
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("check_dependencies")


def test_all_manifests(audit):
    assert set(audit.LOCKS) == {
        "requirements.lock",
        "requirements-quality.txt",
        "requirements-semantic.txt",
    }
    for filename in audit.LOCKS:
        assert audit.pins(audit.ROOT / filename)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "foo==1",
        "foo>=2",
        "foo==1 --hash=sha256:123",
        "-r other.txt",
        "--index-url https://example.org",
        "Foo==1 {h}\nfoo==2 {h}",
    ],
)
def test_reject_unverified_requirements(audit, tmp_path, bad):
    path = tmp_path / "pins"
    path.write_text(bad.format(h="--hash=sha256:" + "a" * 64))
    with pytest.raises(ValueError):
        audit.pins(path)


def test_pillow_advisory(audit):
    issue = {"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": []}
    pkg = {"name": "Pillow", "version": "13.0.0", "vulns": [issue]}

    def blocked(manifest="requirements.lock"):
        return audit.evaluate(manifest, {"pillow": pkg["version"]}, [pkg], 1)

    assert not blocked()
    assert blocked("requirements-quality.txt")
    issue["fix_versions"] = ["13.0.1"]
    assert blocked()
    issue.update(id="other", fix_versions=[])
    assert blocked()
    issue["aliases"] = ["CVE-2026-137940"]
    assert not blocked()
    pkg["version"] = "13.0.1"
    assert blocked()


def test_incomplete_results_block(audit):
    pkg = {"name": "example", "version": "1", "vulns": []}
    for rows, code in [
        ([], 0),
        ([pkg, pkg], 0),
        ([pkg], 1),
        ([dict(pkg, skip_reason="unknown")], 0),
    ]:
        with pytest.raises(RuntimeError):
            audit.evaluate("requirements.lock", {"example": "1"}, rows, code)


def test_other_manifests_checked_after_failure(audit, monkeypatch):
    seen = []

    def fail(name):
        seen.append(name)
        if len(seen) == 1:
            raise RuntimeError()
        return False

    monkeypatch.setattr(audit, "audit", fail)
    assert audit.main() == 1 and tuple(seen) == audit.LOCKS
