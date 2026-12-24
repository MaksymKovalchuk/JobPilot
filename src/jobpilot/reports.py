"""Owner reports. Count a regional family once, on its first local discovery date."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from statistics import mean, median
from zoneinfo import ZoneInfo

from .app import database, read
from .career import ALL_TRACKS, best, literal_role, routes
from .feeds import Post, rank
from .i18n import tr
from .insights import Info, salary
from .matching import evaluate
from .queue import PRIMARY

DAYS = {"daily": 1, "weekly": 7, "tracks": 30, "skills": 30}


@dataclass
class Group:
    count: int = 0
    scores: list[int] = field(default_factory=list)
    salaries: list[float] = field(default_factory=list)
    gaps: Counter[str] = field(default_factory=Counter)
    strong: int = 0
    single: Counter[str] = field(default_factory=Counter)


@dataclass
class Stats:
    start: date
    stop: date
    scans: int = 0
    errors: int = 0
    rows: int = 0
    active_days: int = 0
    total: Group = field(default_factory=Group)
    tracks: dict[str, Group] = field(default_factory=dict)


def window(zone, kind, now=None, completed=False):
    today = (now or datetime.now(zone)).astimezone(zone).date()
    stop = today + timedelta(days=1)
    if completed:
        stop = today - timedelta(days=today.weekday() if kind == "weekly" else 0)
    return stop - timedelta(days=DAYS[kind]), stop


def boundary(day, zone):
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def observations(home, start, stop, zone):
    lo, hi = (boundary(d, zone) for d in (start, stop))
    with database(home, True) as conn:
        q = conn.exec_driver_sql
        q("BEGIN")
        scans = q(
            """SELECT stamp,errors,listings
            FROM scans WHERE stamp>=? AND stamp<?""",
            (int(lo.timestamp()), int(hi.timestamp())),
        ).all()
        counts = (
            len(scans),
            sum(r[1] or 0 for r in scans),
            sum(r[2] or 0 for r in scans),
            len({datetime.fromtimestamp(r[0], zone).date() for r in scans}),
        )
        rows = q(
            f"""WITH first_seen AS (
            SELECT r.family, min(j.created_at) AS first FROM jobs j
            JOIN recommendations r ON r.job_id=j.id GROUP BY r.family
            HAVING first>=? AND first<?)
            SELECT r.family,j.title,j.company,s.source,s.external_id,s.description,r.tier
            FROM jobs j JOIN recommendations r ON j.id=r.job_id
            JOIN first_seen f ON r.family=f.family {PRIMARY}
            WHERE j.status!='review' AND r.tier>0 AND j.created_at<?
            ORDER BY r.family,r.tier DESC,r.points DESC,j.id""",
            (lo.strftime("%F %T"), hi.strftime("%F %T"), hi.strftime("%F %T")),
        ).all()
    return counts, rows


def neutral(label):
    if label.startswith("English "):
        return label.split(" (")[0]
    return re.sub(r" \d+\+ р\. \(треба (\d+)\+\)$", r" \1+ р.", label)


def collect(home, kind, now=None, completed=False):
    profile, prefs = read(home)
    zone = ZoneInfo(prefs.timezone)
    start, stop = window(zone, kind, now, completed)
    counts, rows = observations(home, start, stop, zone)
    result = Stats(start, stop, *counts)
    seen = set()
    for family, title, company, source, key, body, tier in rows:
        if family in seen or not rank(Post(source, key, "", title, company, body), prefs):
            continue
        seen.add(family)
        match = evaluate(title, body, profile)
        track, _ = best(routes(title, body, prefs.tracks + prefs.packs), match.hits)
        role = (
            track.name
            if track
            else next((r for r in prefs.roles if literal_role(r, title)), tr("reports.other"))
        )
        info = Info()
        salary(info, body, prefs, None)
        if not info.salary_listed:
            salary(info, title, prefs, None)
        gaps = {neutral(g) for g in match.verify}
        for group in (result.total, result.tracks.setdefault(role, Group())):
            group.count += 1
            group.strong += int(tier == 4)
            if match.technical is not None:
                group.scores.append(match.technical)
            if info.comparable is not None:
                group.salaries.append(info.comparable)
            group.gaps.update(sorted(gaps))
            if len(gaps) == 1 and match.technical is not None and len(match.hits) >= 2:
                group.single.update(gaps)
    return result


def brief(group):
    score = f"{mean(group.scores):.0f}% (n={len(group.scores)})" if group.scores else "—"
    return f"{group.count} · {score}"


def gap_lines(group, limit):
    return [
        f"• {' '.join(label.split())[:65]} — {count}/{group.count} ({count / group.count:.0%})"
        for label, count in group.gaps.most_common(limit)
    ]


def render(home, kind, now=None, completed=False, track_key=""):
    prefs = read(home)[1]
    if track_key and track_key not in prefs.tracks + prefs.packs:
        return tr("reports.keys") + ", ".join(prefs.tracks + prefs.packs)
    stats = collect(home, kind, now, completed)
    title = tr("reports." + kind)
    group = stats.total
    if track_key:
        name = ALL_TRACKS[track_key].name
        title += " · " + name
        group = stats.tracks.get(name, Group())
    lines = [title, f"{stats.start} — {stats.stop - timedelta(days=1)} · {prefs.timezone}"]
    if kind != "daily":
        lines.append(tr("reports.coverage", stats.active_days, DAYS[kind]))
    if kind in ("daily", "weekly") or stats.errors or not stats.scans:
        lines.append(tr("reports.scans", stats.scans, stats.rows, stats.errors))
    lines.append(tr("reports.unique", group.count, group.strong))
    if not group.count:
        return "\n".join(lines + [tr("reports.empty")])
    if kind != "skills":
        lines += ["", tr("reports.legend")]
        ordered = sorted(stats.tracks.items(), key=lambda x: (-x[1].count, x[0]))
        limit = {"daily": 3, "weekly": 6, "tracks": 16}[kind]
        for name, g in ordered[:limit]:
            lines.append(f"• {' '.join(name.split())[:50]} · {brief(g)}")
            if kind == "tracks" and g.gaps:
                label, n = g.gaps.most_common(1)[0]
                lines.append(tr("reports.common", " ".join(label.split())[:35], n, g.count))
            if len(g.salaries) >= 3 and prefs.pay:
                lines.append(
                    tr(
                        "reports.pay",
                        round(median(g.salaries)),
                        prefs.pay.currency,
                        prefs.pay.basis,
                        prefs.pay.period,
                        len(g.salaries),
                    )
                )
        if len(ordered) > limit:
            lines.append(tr("reports.more", len(ordered) - limit))
        if kind == "tracks":
            lines.append(tr("reports.basis"))
            if prefs.tracks or prefs.packs:
                lines.append(tr("reports.keys") + ", ".join(prefs.tracks + prefs.packs))
    if kind != "tracks":
        lines += ["", tr("reports.unconfirmed")]
        lines += gap_lines(group, {"daily": 3, "weekly": 5, "skills": 10}[kind]) or [
            tr("reports.none")
        ]
        if kind in ("skills", "weekly") and group.single:
            term, n = group.single.most_common(1)[0]
            lines.append(tr("reports.single", " ".join(term.split())[:64], n))
        if kind == "skills":
            lines.append(tr("reports.evidence"))
            if not track_key and (prefs.tracks or prefs.packs):
                lines.append(tr("reports.keys") + ", ".join(prefs.tracks + prefs.packs))
        elif kind == "weekly":
            lines.append(tr("reports.commands"))
    # Telegram measures message limits in UTF-16 code units.
    text = "\n".join(lines)
    if len(text.encode("utf-16-le")) > 8000:
        return (
            text.encode("utf-16-le")[:7900].decode("utf-16-le", "ignore").rsplit("\n", 1)[0]
            + "\n… /skills"
        )
    return text
