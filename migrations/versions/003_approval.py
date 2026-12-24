"""Owner-only package review. No submission queue."""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("""CREATE TABLE package_edits(
        version TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL,
        PRIMARY KEY(version,field))""")
    op.execute("""CREATE TABLE approvals(
        token TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
        owner TEXT NOT NULL, version TEXT NOT NULL, created INTEGER NOT NULL,
        expires INTEGER NOT NULL, updated INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('presenting','pending','approved','cancelled','stale','expired','unknown')),
        payload TEXT NOT NULL, cv BLOB NOT NULL, letter BLOB NOT NULL, digest TEXT NOT NULL)""")
    op.execute("""CREATE UNIQUE INDEX one_active_review ON approvals(job_id)
        WHERE state IN ('presenting','pending','approved')""")
    op.execute("""CREATE TRIGGER frozen_package BEFORE UPDATE OF
        token,owner,version,job_id,created,expires,payload,cv,letter,digest ON approvals
        BEGIN SELECT RAISE(ABORT,'immutable review'); END""")
    for table, fields, condition, jid in [
        (
            "jobs",
            "title,company,status",
            "OLD.title IS NOT NEW.title OR OLD.company IS NOT NEW.company OR NEW.status NOT IN ('new','saved')",
            "NEW.id",
        ),
        (
            "source_posts",
            "description,url",
            "OLD.description IS NOT NEW.description OR OLD.url IS NOT NEW.url",
            "NEW.job_id",
        ),
    ]:
        op.execute(f"""CREATE TRIGGER revoke_{table} AFTER UPDATE OF {fields} ON {table}
            WHEN {condition} BEGIN
            UPDATE approvals SET state='stale',updated=unixepoch()
            WHERE job_id={jid} AND state IN ('presenting','pending','approved'); END""")


def downgrade():
    op.execute("DROP TRIGGER revoke_jobs")
    op.execute("DROP TRIGGER revoke_source_posts")
    op.execute("DROP TABLE approvals")
    op.execute("DROP TABLE package_edits")
