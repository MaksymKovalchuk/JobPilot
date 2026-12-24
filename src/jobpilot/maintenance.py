"""Owner-only local maintenance. One writer, bounded retention and fail-closed previews."""

import gc
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from . import backup
from .app import database, guard
from .documents import render

DAY = 86400
KEEP = 5
PACKAGE = re.compile(r"([1-9][0-9]{0,14})-([a-f0-9]{12})")
ARTIFACTS = {"package.json", "cv.pdf", "letter.pdf", "answers.txt", "letter.txt"}


@dataclass(frozen=True)
class Plan:
    jobs: tuple
    scans: tuple
    drafts: tuple
    cache: tuple
    backups: tuple
    invalid: int
    token: str

    @property
    def changes(self):
        return bool(self.jobs or self.scans[0] or self.drafts or self.cache or self.backups)


def size(path):
    if path.is_symlink() or not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if not p.is_symlink() and p.is_file())


def rss():
    try:
        return (
            int(
                subprocess.check_output(
                    ["/bin/ps", "-o", "rss=", "-p", str(os.getpid())], timeout=3
                )
            )
            * 1024
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def children(folder):
    if folder.is_symlink():
        raise ValueError("unsafe folder")
    return sorted(folder.iterdir()) if folder.exists() else []


def fingerprint(path):
    if path.is_symlink():
        raise ValueError("unsafe path")
    st = path.stat()
    return (path.name, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def stamp(path):
    if path.is_symlink():
        raise ValueError("unsafe file")
    if path.is_file():
        return (fingerprint(path),)
    return (fingerprint(path), *(fingerprint(p) for p in sorted(path.rglob("*"))))


def verified(home):
    good = []
    invalid = 0
    for p in children(home / "backups"):
        if not re.fullmatch(r"snapshot-[a-z0-9_]{8}", p.name):
            continue
        try:
            if p.is_symlink() or not p.is_dir():
                raise ValueError("unsafe backup")
            backup.drill(p)
            good.append((p.stat().st_mtime_ns, p))
        except (ValueError, OSError, sqlite3.Error, SQLAlchemyError, KeyError):
            invalid += 1
    return [p for _, p in sorted(good, reverse=True)], invalid


class Busy(ValueError):
    pass


def owner_check(q, owner):
    if not owner or str(owner) != q("SELECT value FROM settings WHERE name='owner'").scalar():
        raise PermissionError("owner")
    if q("""SELECT 1 FROM applications WHERE state='sending'
        UNION ALL SELECT 1 FROM approvals WHERE state='presenting'
        UNION ALL SELECT 1 FROM delivery WHERE state IN ('sending') LIMIT 1""").scalar():
        raise Busy("busy")


def untouched(folder, match, jid):
    raw = (folder / "package.json").read_bytes()
    if hashlib.sha256(raw).hexdigest()[:12] != match[2]:
        return False
    pack = json.loads(raw)
    if pack["job"]["id"] != jid:
        return False
    answers = "\n\n".join(f"{k}\n{v}" for k, v in pack["answers"].items())
    return all(
        (folder / name).read_bytes() == data
        for name, data in (
            ("answers.txt", answers.encode()),
            ("letter.txt", pack["letter_text"].encode()),
            ("cv.pdf", render(pack["cv"])),
            ("letter.pdf", render(pack["letter"])),
        )
    )


def files(home, protected, now):
    drafts = []
    cache = []
    retain = set()
    for folder in children(home / "drafts"):
        match = PACKAGE.fullmatch(folder.name)
        if not match:
            continue
        jid = int(match[1])
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("unsafe package")
        if jid in protected:
            continue
        entries = children(folder)
        if any(p.is_symlink() for p in entries):
            raise ValueError("unsafe file")
        for p in entries:
            if (
                p.is_file()
                and re.fullmatch(r"jobpilot-[a-z0-9_]{8}\.tmp", p.name)
                and p.stat().st_mtime < now - DAY
            ):
                cache.append(p)
        if (
            {p.name for p in entries} == ARTIFACTS
            and all(p.is_file() for p in entries)
            and max(p.stat().st_mtime for p in [folder, *entries]) < now - 30 * DAY
        ) and untouched(folder, match, jid):
            drafts.append(folder)
            continue
        retain.add(jid)
    # Reserved for disposable local model outputs, never weights or arbitrary files.
    for p in children(home / "cache"):
        if p.is_symlink() or not p.is_file():
            continue
        if (
            re.fullmatch(r"(?:ai|embedding)-[0-9a-f]{64}\.cache", p.name)
            and p.stat().st_mtime < now - 30 * DAY
        ):
            cache.append(p)
        if re.fullmatch(r"jobpilot-[a-z0-9_]{8}\.tmp", p.name) and p.stat().st_mtime < now - DAY:
            cache.append(p)
    return tuple(drafts), tuple(cache), retain


def plan(home, q, owner, now, checked=None):
    owner_check(q, owner)
    if any(home.glob(".maintenance-*")):
        raise ValueError("interrupted maintenance")
    protected = {
        row[0]
        for row in q("""SELECT id FROM jobs WHERE status='saved'
        UNION SELECT job_id FROM approvals UNION SELECT job_id FROM applications
        UNION SELECT job_id FROM delivery WHERE state IN ('sending','uncertain')
        UNION SELECT CAST(version AS INTEGER) FROM package_edits""")
    }
    review = {r[0] for r in q("SELECT id FROM jobs WHERE status='review'")}
    drafts, cache, retain = files(home, protected | review, now)
    retain.update(
        int(match[1])
        for path in children(home / "drafts")
        if (match := PACKAGE.fullmatch(path.name)) and int(match[1]) in review
    )
    # Do not age a recently saved/restored or recently refreshed vacancy by its first sighting.
    candidates = q(
        """SELECT j.id,j.status FROM jobs j JOIN delivery d ON d.job_id=j.id
        WHERE j.status IN ('new','skipped','review')
        AND max(unixepoch(j.created_at),coalesce((SELECT max(unixepoch(created_at))
            FROM events e WHERE e.job_id=j.id),0)) < ? - CASE j.status WHEN 'skipped' THEN 60 ELSE 90 END *86400
        AND (j.status='skipped' OR (SELECT max(unixepoch(last_seen)) FROM source_posts s
            WHERE s.job_id=j.id) < ?)
        ORDER BY j.id""",
        (now, now - 90 * DAY),
    )
    jobs = tuple(
        (jid, status) for jid, status in candidates if jid not in protected and jid not in retain
    )
    scans = tuple(
        q(
            """SELECT count(*),coalesce(max(id),0),coalesce(sum(sources),0),coalesce(sum(errors),0),
        coalesce(sum(listings),0),coalesce(sum(fresh),0) FROM scans WHERE stamp<?""",
            (now - 90 * DAY,),
        ).one()
    )
    good, invalid = checked or verified(home)
    extra = int(bool(jobs or scans[0] or drafts))
    old = tuple(good[KEEP - extra :])
    digest = hashlib.sha256()
    digest.update(repr((owner, jobs, scans, invalid)).encode())
    for path in (*drafts, *cache, *good):
        digest.update(repr((path.relative_to(home), stamp(path))).encode())
    return Plan(jobs, scans, drafts, cache, old, invalid, digest.hexdigest()[:24])


def preview(home, owner, now=None):
    guard(home)
    with database(home, True) as c:
        c.exec_driver_sql("BEGIN")
        return plan(home, c.exec_driver_sql, owner, int(now or time.time()))


def compact(q, p, now):
    for jid, status in p.jobs:
        # Never reuse an old Telegram job id. Keep feedback, summary and skipped-source keys.
        if status == "skipped":
            q("UPDATE source_posts SET description='',url='' WHERE job_id=?", (jid,))
        else:
            q("DELETE FROM source_posts WHERE job_id=?", (jid,))
        q("UPDATE jobs SET title='',company=NULL WHERE id=?", (jid,))
        q("UPDATE recommendations SET explanation='',learned='' WHERE job_id=?", (jid,))
        q("DELETE FROM delivery WHERE job_id=?", (jid,))
    if p.scans[0]:
        for name, n in zip(
            ("count", "sources", "errors", "listings", "fresh"),
            (p.scans[0], *p.scans[2:]),
            strict=True,
        ):
            q(
                """INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name)
                DO UPDATE SET value=CAST(value AS INTEGER)+excluded.value""",
                ("archived_scans_" + name, str(n)),
            )
        q("DELETE FROM scans WHERE stamp<?", (now - 90 * DAY,))
    if q("PRAGMA foreign_key_check").first():
        raise ValueError("integrity")


def execute(home, owner, token=None, *, automatic=False, now=None):
    now = int(now or time.time())
    guard(home)
    if not automatic and not token:
        raise ValueError("preview required")

    # Run restore drills before taking the writer lock, then verify the
    # inventory has not changed while waiting for the writer.
    def inventory():
        return tuple(
            stamp(path)
            for path in children(home / "backups")
            if path.name.startswith("snapshot-") and not path.is_symlink()
        )

    before = inventory()
    checked = verified(home)
    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        if (
            automatic
            and q(
                """SELECT 1 FROM settings WHERE (name='paused' AND value='1')
            OR (name='maintenance_at' AND CAST(value AS INTEGER)>?)""",
                (now - 7 * DAY,),
            ).scalar()
        ):
            return None
        if before != inventory():
            raise ValueError("backup changed")
        p = plan(home, q, owner, now, checked)
        if not automatic and token != p.token:
            raise ValueError("stale plan")
        targets = (*p.drafts, *p.cache, *p.backups)
        checks = {path: stamp(path) for path in targets}
        if p.jobs or p.scans[0] or p.drafts:
            backup.snapshot(home)
        if p.backups:
            # snapshot() already verified the new restore before publication.
            kept = set(checked[0]) - set(p.backups)
            if (
                not set(before).issubset(inventory())
                or len(kept) + int(bool(p.jobs or p.scans[0] or p.drafts)) < KEEP
            ):
                raise ValueError("backup rotation")
        # Stage by rename. A failed transaction restores the files. A crash leaves
        # the stage private and outside the scope of future automatic deletions.
        stage = Path(tempfile.mkdtemp(prefix=".maintenance-", dir=home))
        moved = []
        try:
            for path in targets:
                if (
                    any((home / d).is_symlink() for d in path.relative_to(home).parents)
                    or stamp(path) != checks[path]
                ):
                    raise ValueError("stale file")
                dest = stage / path.relative_to(home)
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                path.rename(dest)
                moved.append((path, dest))
                if stamp(dest) != checks[path]:
                    raise ValueError("changed file")
            compact(q, p, now)
            q("INSERT OR REPLACE INTO settings VALUES('maintenance_at',?)", (str(now),))
            c.commit()
        except BaseException:
            c.rollback()
            for src, dest in reversed(moved):
                if not src.exists() and not src.is_symlink():
                    dest.rename(src)
            if not any(dest.exists() or dest.is_symlink() for _, dest in moved):
                shutil.rmtree(stage)
            raise
        shutil.rmtree(stage)
    gc.collect()
    return p
