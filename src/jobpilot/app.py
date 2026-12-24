import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, inspect

from .profile import Preferences, Profile

ROOT = Path(__file__).resolve().parents[2]
DB = "jobpilot.sqlite3"


def config():
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    return cfg


@contextmanager
def database(home, readonly=False):
    url = URL.create("sqlite", database=str(home / DB))
    if readonly:
        url = URL.create(
            "sqlite", database=(home / DB).resolve().as_uri(), query={"mode": "ro", "uri": "true"}
        )
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
            yield conn
    finally:
        engine.dispose()


def guard(home):
    for path in (home, home / DB, home / "profile.json", home / "preferences.json"):
        if path.is_symlink() or (path.exists() and path.stat().st_mode & 0o077):
            raise ValueError("private permissions")
    if any((parent / ".git").exists() for parent in home.parents):
        if subprocess.check_output(["git", "ls-files", "--", home.name], cwd=home.parent):
            raise ValueError("tracked private file")
        for name in (
            "profile.json",
            "preferences.json",
            DB,
            DB + "-wal",
            DB + "-shm",
            "backup.json",
            "resume.json",
            "drafts/example/package.json",
        ):
            subprocess.run(
                ["git", "check-ignore", "-q", "--", str(Path(home.name) / name)],
                cwd=home.parent,
                check=True,
                stderr=subprocess.DEVNULL,
            )


def seed(path, data):
    # Publish only complete files and never replace an edited profile.
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass


def read(home):
    from .career import PACKS

    profile = Profile.model_validate_json((home / "profile.json").read_bytes())
    prefs = Preferences.model_validate_json((home / "preferences.json").read_bytes())
    # A pack declares terms to look for, never skills the candidate possesses.
    if prefs.packs:
        profile.vocabulary = list(
            dict.fromkeys(
                [*profile.vocabulary, *(term for pack in prefs.packs for term in PACKS[pack].focus)]
            )
        )
    return profile, prefs


def init(home):
    guard(home)
    home.mkdir(mode=0o700, exist_ok=True)
    for name in ("profile.json", "preferences.json"):
        path = home / name
        if not path.exists():
            data = (ROOT / "examples" / name).read_bytes()
            seed(path, data)
    read(home)
    (home / DB).touch(mode=0o600, exist_ok=True)
    with database(home) as conn:
        cfg = config()
        cfg.attributes["connection"] = conn
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        command.upgrade(cfg, "head")
        conn.commit()


def doctor(home):
    guard(home)
    profile, prefs = read(home)
    if not (home / DB).is_file():
        raise ValueError("missing database")
    with database(home, True) as conn:
        head = ScriptDirectory.from_config(config()).get_current_head()
        if conn.exec_driver_sql("select version_num from alembic_version").scalar_one() != head:
            raise ValueError("schema")
        if not {
            "jobs",
            "source_posts",
            "events",
            "settings",
            "delivery",
            "approvals",
            "package_edits",
            "applications",
            "progress",
            "usage_log",
            "scans",
            "feedback",
            "recommendations",
            "digests",
        } <= set(inspect(conn).get_table_names()):
            raise ValueError("tables")
        if (
            conn.exec_driver_sql("pragma quick_check").scalar_one() != "ok"
            or conn.exec_driver_sql("pragma foreign_key_check").first()
        ):
            raise ValueError("integrity")
        count = conn.exec_driver_sql("select count(*) from jobs").scalar_one()
    missing = [k for k, v in prefs.model_dump().items() if v is None or v == {}]
    kind = "DEMO" if any(f.source == "example" for f in profile.facts) else "PRIVATE"
    return (
        f"JobPilot · Sprint 11.5 · LOCAL · {kind}\nSQLite {head} OK · jobs {count} · facts {len(profile.facts)} · roles {len(prefs.roles)}\nPending: "
        + (", ".join(missing) or "none")
    )
