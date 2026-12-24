"""Recruiting progress is independent of irreversible delivery status."""

from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("""CREATE TABLE progress(
      id INTEGER PRIMARY KEY, application TEXT NOT NULL REFERENCES applications(id),
      stage TEXT NOT NULL CHECK(stage IN ('applied','reply','interview','offer','declined','withdrawn')),
      changed INTEGER NOT NULL, due INTEGER, reminder TEXT CHECK(reminder IN ('pending','sending','sent','unknown'))
    )""")
    op.execute("CREATE INDEX latest_stage ON progress(application,id DESC)")
    op.execute("""CREATE TRIGGER track_submission AFTER UPDATE OF state ON applications
        WHEN NEW.state IN ('received','reported') AND OLD.state NOT IN ('received','reported')
        BEGIN INSERT INTO progress(application,stage,changed,due,reminder)
        VALUES(NEW.id,'applied',NEW.updated,NEW.updated+604800,'pending'); END""")
    op.execute("""INSERT INTO progress(application,stage,changed,due,reminder)
      SELECT id,'applied',updated,updated+604800,'pending' FROM applications WHERE state IN ('received','reported')""")
    op.execute(
        """CREATE TABLE usage_log(id INTEGER PRIMARY KEY, started INTEGER NOT NULL DEFAULT (unixepoch()), usd REAL)"""
    )
    op.execute(
        "CREATE TABLE scans(id INTEGER PRIMARY KEY, stamp INTEGER DEFAULT (unixepoch()), sources INTEGER, errors INTEGER, listings INTEGER, fresh INTEGER)"
    )


def downgrade():
    op.execute("DROP TRIGGER track_submission")
    for table in ("progress", "usage_log", "scans"):
        op.execute("DROP TABLE " + table)
