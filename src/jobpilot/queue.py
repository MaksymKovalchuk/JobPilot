from .advice import review
from .app import database, read
from .boards import LOCATED, identity
from .feeds import rank
from .i18n import storage_locale, tr
from .insights import analyse, fx
from .personal import measure, record, rerank


def flag(home, name, value=None):
    with database(home) as c:
        if value is not None:
            c.exec_driver_sql(
                "insert into settings values(?,?) on conflict(name) do update set value=excluded.value",
                (name, value),
            )
            c.commit()
        return c.exec_driver_sql("select value from settings where name=?", (name,)).scalar()


@storage_locale()
def classify(q, jid, post, prefs, rate, profile):
    place = post.body.partition("\n")[0][:160] if post.source in LOCATED else ""
    a = analyse(post.title, post.body, prefs, rate, place=place)
    result = review(post.title, post.body, profile, prefs, a, place)
    measure(q, jid, post, a, result)
    if q("select 1 from events where job_id=? and kind='restored'", (jid,)).scalar():
        return
    status = "review" if a.filter_reason or not rank(post, prefs) else "new"
    q("update jobs set status=? where id=? and status in ('new','review')", (status, jid))
    return status


# One deterministic primary per job, preferring the board to user-supplied text.
PRIMARY = """join source_posts s on s.id=(
    select p.id from source_posts p where p.job_id=j.id
    order by (p.source='alert'),(p.source='hn'),p.id limit 1)"""
FIELDS = """j.*, (SELECT family FROM recommendations WHERE job_id=j.id) AS family,
    (SELECT points FROM recommendations WHERE job_id=j.id) AS points,
    (SELECT explanation FROM recommendations WHERE job_id=j.id) AS explanation,
    (SELECT learned FROM recommendations WHERE job_id=j.id) AS learned,s.url,s.source,s.description,d.state,
    (select group_concat(p.source) from source_posts p where p.job_id=j.id) as sources"""


def duplicate(q, post):
    url = identity(post.url)
    if url:
        match = q(
            "select job_id from source_posts where source<>? and job_identity(url)=? limit 1",
            (post.source, url),
        ).scalar()
        if match:
            return match
    if post.company and len(post.body) >= 180:
        return q(
            """select j.id from jobs j join source_posts p on p.job_id=j.id
         where j.title=? collate nocase and j.company=? collate nocase
         and p.source<>? and p.description=? and not exists
         (select 1 from source_posts other where other.job_id=j.id and other.source=?)
         limit 1""",
            (post.title, post.company, post.source, post.body, post.source),
        ).scalar()
    return None


def reclassify(home):
    from .feeds import Post

    profile, prefs = read(home)
    rate = fx(flag(home, "usd"))
    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        for jid, *fields in q(
            f"select j.id,s.source,s.external_id,s.url,j.title,j.company,s.description from jobs j {PRIMARY} where status in ('new','review')"
        ).all():
            classify(q, jid, Post(*fields), prefs, rate, profile)
        rerank(q)
        c.commit()


def lookup(home, jid):
    with database(home, True) as c:
        return (
            c.exec_driver_sql(
                f"select {FIELDS} from jobs j {PRIMARY} join delivery d on d.job_id=j.id where j.id=?",
                (jid,),
            )
            .mappings()
            .first()
        )


def ingest(home, posts, *, receipts=None):
    rate = fx(flag(home, "usd"))
    profile, prefs = read(home)
    count = 0
    with database(home) as c:
        q = c.exec_driver_sql
        q("BEGIN IMMEDIATE")
        c.connection.driver_connection.create_function(
            "job_identity", 1, identity, deterministic=True
        )
        for post in posts:
            priority = rank(post, prefs)
            if not priority:
                continue
            key = (post.source, post.key)
            existing = q(
                "select job_id from source_posts where source=? and external_id=?", key
            ).scalar()
            jid = existing or duplicate(q, post)
            if jid is not None and not q("SELECT 1 FROM delivery WHERE job_id=?", (jid,)).scalar():
                if receipts is not None:
                    receipts.append((jid, False))
                continue
            fresh = jid is None
            if fresh:
                jid = q(
                    "insert into jobs(title,company) values(?,?)", (post.title, post.company)
                ).lastrowid
                q("insert into delivery(job_id,priority) values(?,?)", (jid, priority))
            q(
                """insert into source_posts(job_id,source,external_id,url,description) values(?,?,?,?,?)
                 on conflict(source,external_id) do update set last_seen=current_timestamp,
                 url=excluded.url,description=excluded.description""",
                (jid, *key, post.url, post.body),
            )
            primary = q(
                f"select s.source,s.external_id from jobs j {PRIMARY} where j.id=?", (jid,)
            ).first()
            if receipts is not None:
                receipts.append((jid, fresh))
            if tuple(primary) == key:
                q("update jobs set title=?,company=? where id=?", (post.title, post.company, jid))
                status = classify(q, jid, post, prefs, rate, profile)
                count += int(fresh and status == "new")
        rerank(q)
        c.commit()
    return count


def decide(home, jid, status, previous="new"):
    if (previous, status) not in {
        ("new", "saved"),
        ("new", "skipped"),
        ("saved", "skipped"),
        ("review", "new"),
    }:
        return False
    with database(home) as c:
        if not c.exec_driver_sql(
            "update jobs set status=? where id=? and status=? and exists(select 1 from delivery where job_id=jobs.id)",
            (status, jid, previous),
        ).rowcount:
            return False
        if previous == "review":
            c.exec_driver_sql("update delivery set state='sent' where job_id=?", (jid,))
        c.exec_driver_sql(
            "insert into events(job_id,kind) values(?,?)",
            (jid, "restored" if previous == "review" else status),
        )
        if status in ("saved", "skipped"):
            record(
                c.exec_driver_sql,
                jid,
                "saved" if status == "saved" else "pending" if previous == "new" else "neutral",
            )
        c.commit()
        return True


def cards(home, status, limit=5, cursor=0):
    where = "j.status='new' and d.state='pending'" if status == "pending" else "j.status=?"
    args = () if status == "pending" else (status,)
    if status == "top":
        where = """j.status='new' AND s.last_seen>=datetime('now','-14 days')
         AND EXISTS (SELECT 1 FROM recommendations r WHERE r.job_id=j.id AND r.tier>=2 AND r.points>=45
            AND NOT EXISTS (SELECT 1 FROM applications a JOIN recommendations other ON a.job_id=other.job_id
                WHERE other.family=r.family AND a.state IN ('sending','received','reported','unknown')))"""
        args = ()
    if cursor:
        where += (
            " and (-d.priority,-j.id) > (select -priority,-job_id from delivery where job_id=?)"
        )
        args = (*args, cursor)
    order = (
        "points desc,d.priority desc,j.id desc" if status == "top" else "d.priority desc,j.id desc"
    )
    with database(home, True) as c:
        return (
            c.exec_driver_sql(
                f"""select {FIELDS} from jobs j
            {PRIMARY} join delivery d on d.job_id=j.id
            where {where} order by {order} limit ?""",
                (*args, limit),
            )
            .mappings()
            .all()
        )


def transition(home, jid, before, after):
    with database(home) as c:
        n = c.exec_driver_sql(
            "update delivery set state=? where job_id=? and state=?", (after, jid, before)
        ).rowcount
        c.commit()
        return bool(n)


def gaps(home):
    from collections import Counter

    profile, prefs = read(home)
    counts = Counter()
    rows = cards(home, "new", 100) + cards(home, "saved", 100)
    for row in rows:
        title, body = row["title"], row["description"]
        result = review(title, body, profile, prefs, analyse(title, body, prefs))
        counts.update(dict.fromkeys(result.match.verify + result.missing, 1))
    return (
        tr("queue.unconfirmed_requirements_sample_0_jobs", len(rows))
        + (
            "\n".join(f"{k} — {v}" for k, v in counts.most_common(10))
            or tr("queue.no_matches_found")
        )
        + tr("queue.confirm_what_you_have_done_and_can_support_wit")
    )


def grouped(home, status, limit=6, cursor=0):
    """Group near-identical regional listings only for display. Keep every original ID."""
    import re
    from collections import defaultdict

    rows = cards(home, status, 2147483647)
    groups = defaultdict(list)
    for row in rows:
        place, _, body = row["description"].partition("\n")
        key = row["id"]
        if row["source"] in LOCATED and row["company"] and place and len(body) >= 300:
            title = re.sub(
                r"(?:\s+\|\s+(?:US|USA|Canada|UK|United States|Remote|Europe|EMEA|Germany|Spain|France|Australia|Poland|Netherlands))+$",
                "",
                row["title"],
                flags=re.IGNORECASE,
            )
            key = (row["company"].casefold(), title.casefold(), body[:1200].casefold())
        groups[key].append(row)
    output = []
    for group in groups.values():
        places = [r["description"].partition("\n")[0] for r in group]
        if len(set(places)) != len(group) or len(group) > 12:
            output.extend(group)
        else:
            output.append(
                dict(
                    group[0],
                    variants=[(r["id"], p) for r, p in zip(group[1:], places[1:], strict=True)],
                )
            )
    if cursor:
        ids = [r["id"] for r in output]
        if cursor in ids:
            output = output[ids.index(cursor) + 1 :]
        else:
            return cards(home, status, limit, cursor)
    return output[:limit]
