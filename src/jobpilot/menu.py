"""Short Telegram shortcuts and owner navigation. No submission actions here."""

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard

from .i18n import tr

SHORTCUTS = ("start", "top", "jobs", "saved", "applications")
PAGES = {
    "start": (("top", "jobs"), ("saved", "applications"), ("search", "reports"), ("settings",)),
    "search": (("find",), ("scan", "hidden"), ("sources", "import"), ("approvals",)),
    "reports": (("daily", "weekly"), ("tracks", "skills"), ("stats",)),
    "settings": (("profile", "gaps"), ("tuning", "schedule"), ("language", "system"), ("pause",)),
    "system": (("status", "health"), ("storage", "cleanup")),
}
ACTIONS = {k for rows in PAGES.values() for row in rows for k in row} - PAGES.keys() | {"resume"}


def page(section, paused):
    rows = []
    for row in PAGES[section]:
        keys = ["resume" if k == "pause" and paused else k for k in row]
        rows.append([Button(tr("menu." + k), callback_data="nav:" + k) for k in keys])
    if section != "start":
        parent = "settings" if section == "system" else "start"
        rows.append([Button(tr("menu.back"), callback_data="nav:" + parent)])
    title = "JobPilot · " + tr("menu." + section)
    if section in ("start", "settings"):
        title += "\n" + tr("menu.off" if paused else "menu.on")
    return title, Keyboard(rows)
