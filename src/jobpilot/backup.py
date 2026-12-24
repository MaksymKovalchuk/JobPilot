"""Local-only snapshots. Restore drills never replace the working database."""

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from .app import DB, database, doctor, guard


def manifest(folder):
    return {
        str(f.relative_to(folder)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(folder.rglob("*"))
        if f.is_file() and f.name != "manifest.json"
    }


def copy(source, target):
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError("symlink")
        if path.is_file():
            dest = target / path.relative_to(source)
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
            dest.chmod(0o600)


def drill(folder):
    if folder.is_symlink() or any(f.is_symlink() for f in folder.rglob("*")):
        raise ValueError("symlink")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        restored = Path(tmp)
        copy(folder, restored)
        if manifest(restored) != json.loads((restored / "manifest.json").read_bytes()):
            raise ValueError("snapshot mismatch")
        doctor(restored)
        with database(restored) as c:
            q = c.exec_driver_sql
            q(
                "UPDATE approvals SET state='cancelled' WHERE state IN ('approved','pending','presenting')"
            )
            q("UPDATE applications SET state='unknown' WHERE state='sending'")
            q("UPDATE progress SET reminder=NULL WHERE reminder IN ('pending','sending')")
            q("INSERT OR REPLACE INTO settings VALUES('paused','1')")
            c.commit()
            if (
                q("PRAGMA integrity_check").scalar_one() != "ok"
                or q("PRAGMA foreign_key_check").first()
            ):
                raise ValueError("integrity")
            return q("SELECT count(*) FROM jobs").scalar()


def snapshot(home):
    guard(home)
    base = home / "backups"
    if base.is_symlink():
        raise ValueError("symlink")
    base.mkdir(mode=0o700, exist_ok=True)
    if base.stat().st_mode & 0o077:
        raise ValueError("permissions")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        folder = Path(tmp) / "snapshot"
        folder.mkdir(mode=0o700)
        (folder / DB).touch(mode=0o600)
        with database(home, True) as source, sqlite3.connect(folder / DB) as target:
            source.connection.driver_connection.backup(target)
        for name in ("profile.json", "preferences.json", "resume.json"):
            f = home / name
            if f.is_symlink():
                raise ValueError("symlink")
            if f.is_file():
                (folder / name).write_bytes(f.read_bytes())
                (folder / name).chmod(0o600)
        if (home / "drafts").is_symlink():
            raise ValueError("symlink")
        copy(home / "drafts", folder / "drafts")
        (folder / "manifest.json").write_text(json.dumps(manifest(folder)))
        count = drill(folder)
        os.rename(folder, base / Path(tmp).name.replace("tmp", "snapshot-", 1))
        return count
