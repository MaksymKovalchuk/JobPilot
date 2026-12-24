import socket
import subprocess

import pytest
from sqlalchemy.exc import IntegrityError

from jobpilot.__main__ import main
from jobpilot.app import DB, database, doctor, init, read
from jobpilot.profile import Preferences, location


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("network access")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "CANARY")


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "private"
    init(h)
    return h


def test_idempotent(home):
    p = home / "profile.json"
    p.write_text(p.read_text().replace("Example Candidate", "CANARY"))
    original = p.read_bytes()
    with database(home) as conn:
        conn.exec_driver_sql("insert into jobs(title) values ('Mobile')")
        conn.commit()
    init(home)
    assert p.read_bytes() == original
    result = doctor(home)
    assert "jobs 1" in result and "CANARY" not in result
    assert all(f.stat().st_mode & 0o777 == 0o600 for f in home.iterdir())


def test_constraints(home):
    with database(home) as conn:
        conn.exec_driver_sql("insert into jobs(title) values ('Mobile')")
        stmt = "insert into source_posts(job_id,source,external_id,url,description) values (?,?,'id','url','body')"
        conn.exec_driver_sql(stmt, (1, "a"))
        conn.exec_driver_sql(stmt, (1, "b"))
        for row in [(1, "a"), (999, "c")]:
            with pytest.raises(IntegrityError):
                conn.exec_driver_sql(stmt, row)


def test_missing_db(home):
    (home / DB).unlink()
    assert main(["doctor"], home) == 1
    assert not (home / DB).exists()


def test_privacy(home, capsys):
    p = home / "profile.json"
    p.write_text('{"name":"CANARY"}')
    assert main(["init"], home) == 1
    assert main(["doctor"], home) == 1
    assert "CANARY" not in str(capsys.readouterr())


def test_permissions(home):
    (home / "preferences.json").chmod(0o644)
    assert main(["doctor"], home) == 1


def test_tracked(home):
    subprocess.run(["git", "init", "-q"], cwd=home.parent, check=True)
    subprocess.run(["git", "add", "-f", "private/profile.json"], cwd=home.parent, check=True)
    assert main(["doctor"], home) == 1


def test_rollback(tmp_path, monkeypatch):
    from jobpilot.app import command

    def fail(cfg, revision):
        cfg.attributes["connection"].exec_driver_sql("create table jobs(id integer primary key)")
        raise RuntimeError("interrupted")

    home = tmp_path / "private"
    with monkeypatch.context() as m:
        m.setattr(command, "upgrade", fail)
        with pytest.raises(RuntimeError):
            init(home)
    init(home)
    assert "jobs 0" in doctor(home)


@pytest.mark.parametrize(
    "mode,kwargs,want",
    [
        ("remote", {"countries": {"US"}}, "skip"),
        ("remote", {"countries": {"PL", "DE"}}, "match"),
        ("remote", {}, "review"),
        ("remote", {"worldwide": True}, "match"),
        ("hybrid", {"countries": {"PL"}, "city": "Warsaw", "days": 2}, "match"),
        ("hybrid", {"countries": {"PL"}, "city": "Warsaw", "days": 3}, "skip"),
        ("hybrid", {"countries": {"PL"}, "city": "Krakow", "days": 1}, "skip"),
        ("hybrid", {"countries": {"PL"}, "city": "Warsaw"}, "review"),
        ("onsite", {}, "skip"),
        ("unknown", {}, "review"),
    ],
)
def test_geo(mode, kwargs, want):
    p = Preferences(
        roles=["Mobile"],
        modes=["remote", "hybrid"],
        preferred_regions=["Europe"],
        work_country="PL",
        hybrid_cities=["Warsaw"],
        max_office_days_week=2,
    )
    assert location(p, mode, **kwargs) == want


def test_unknown(home):
    _, p = read(home)
    assert location(p, "remote", countries={"PL"}) == "review"


def test_git_ignore_nested(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    folder = tmp_path / "app"
    folder.mkdir()
    home = folder / "private"
    assert main(["init"], home) == 1
    assert not home.exists()
    (folder / ".gitignore").write_text("private/\n")
    assert main(["init"], home) == 0
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    assert b"private/" not in subprocess.check_output(["git", "ls-files"], cwd=tmp_path)


def test_aborted_seed(tmp_path, monkeypatch):
    import os

    def abort(*args):
        raise OSError("disk failure")

    home = tmp_path / "private"
    with monkeypatch.context() as m:
        m.setattr(os, "link", abort)
        assert main(["init"], home) == 1
    assert not (home / "profile.json").exists()
    init(home)
    assert "DEMO" in doctor(home)
