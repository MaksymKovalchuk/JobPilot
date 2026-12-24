from .career import ALL_TRACKS as TRACKS
from .i18n import tr
from .profile import Preferences, Profile


def profile_text(profile: Profile, p: Preferences) -> str:
    pay = (
        f"{p.pay.minimum} {p.pay.currency} {p.pay.basis}/{p.pay.period}"
        if p.pay
        else tr("presentation.verify_2")
    )
    return (
        tr(
            "bot.0_english_1_2_3_4_worldwide_relocation_5",
            profile.title,
            profile.english,
            p.work_country or "?",
            ", ".join(p.modes),
            pay,
            tr("profile_ui.yes" if p.relocation_worldwide else "presentation.verify_2"),
        )
        + (tr("bot.us_office_and_us_only_roles_in_hidden") if p.exclude_us_local else "")
        + "\n".join(p.roles)
        + (
            "\n\n"
            + tr("career.header")
            + "\n"
            + "\n".join(
                tr("career.priority." + str(level))
                + " · "
                + ", ".join(
                    t.name
                    for k, t in TRACKS.items()
                    if k in p.tracks + p.packs and t.priority == level
                )
                for level in (4, 3, 2)
                if any(TRACKS[k].priority == level for k in p.tracks + p.packs)
            )
            if p.tracks or p.packs
            else ""
        )
    )
