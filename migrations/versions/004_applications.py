"""Track per-form consent and durable one-shot delivery."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("""CREATE TABLE applications(
        id TEXT PRIMARY KEY, approval TEXT NOT NULL REFERENCES approvals(token),
        job_id INTEGER NOT NULL REFERENCES jobs(id), url TEXT NOT NULL,
        plan TEXT NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('preview','ready','manual','cancelled','sending','received','rejected','unknown','reported')),
        http_status INTEGER)""")
    op.execute("""CREATE UNIQUE INDEX one_attempt_per_url ON applications(url)
        WHERE state IN ('sending','received','unknown','reported')""")
    op.execute("""CREATE UNIQUE INDEX one_attempt_per_job ON applications(job_id)
        WHERE state IN ('sending','received','unknown','reported')""")
    op.execute("""CREATE TRIGGER immutable_form BEFORE UPDATE OF id,approval,job_id,url,plan,created ON applications
        BEGIN SELECT RAISE(ABORT,'immutable form'); END""")
    op.execute("""CREATE TRIGGER revoke_form AFTER UPDATE OF state ON approvals
        WHEN NEW.state!='approved' BEGIN UPDATE applications SET state='cancelled',updated=unixepoch()
        WHERE approval=NEW.token AND state IN ('preview','ready','manual'); END""")


def downgrade():
    op.execute("DROP TRIGGER revoke_form")
    op.execute("DROP TABLE applications")
