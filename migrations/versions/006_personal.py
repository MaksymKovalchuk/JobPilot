"""Local preference snapshots and one daily digest per Madrid date."""

from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("""CREATE TABLE recommendations(
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
        family TEXT NOT NULL, tier INTEGER NOT NULL, base INTEGER NOT NULL,
        points INTEGER NOT NULL, tags TEXT NOT NULL, explanation TEXT NOT NULL,
        learned TEXT NOT NULL DEFAULT '')""")
    op.execute("""CREATE TABLE feedback(
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
        family TEXT NOT NULL, tags TEXT NOT NULL, reason TEXT NOT NULL,
        seq INTEGER NOT NULL UNIQUE)""")
    op.execute("""CREATE TABLE digests(
        day TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('sending','sent','unknown')))""")


def downgrade():
    for t in ("digests", "feedback", "recommendations"):
        op.execute("DROP TABLE " + t)
