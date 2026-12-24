import asyncio

import httpx
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keyboard
from telegram.error import TelegramError

from . import applications as app
from .browser import destination
from .greenhouse import endpoint
from .i18n import persisted, tr
from .review_ui import deadline, send


def pending_label(field):
    # Employer labels can coincide with valid message IDs.
    if isinstance(field, dict):
        return field["employer_label"]
    return persisted(field, namespace="greenhouse.")


def keyboard(key, buttons):
    return Keyboard(
        [[Button(text, callback_data=f"{verb}:{key}")] for text, verb in buttons]
        + [[Button(tr("application_ui.cancel_submission"), callback_data="stop:" + key)]]
    )


def label(job, plan):
    return tr(
        "application_ui.0_1_2_package_3",
        job["recipient"],
        job["title"],
        job["url"],
        plan["digest"][:12],
    )


async def preview(home, bot, owner, token):
    key, job, plan, row = await asyncio.to_thread(app.form, home, owner, token)
    header = label(job, plan)
    await send(
        bot,
        owner,
        header
        + "\n\n"
        + (
            persisted(plan["reason"])
            or tr("application_ui.greenhouse_form_verified_no_candidate_data_sent")
        ),
    )
    fields = [
        f"{plan['labels'][name][:130]} [{name}]\n{value}" for name, value in plan["fields"].items()
    ]
    if not fields:
        fields = [f"{q}\n{v}" for _, q, v in job["fields"]]
    if plan["pending"]:
        fields += [
            tr("application_ui.check_on_the_website") + pending_label(s) for s in plan["pending"]
        ]
    block = tr("application_ui.prepared_fields")
    for field in fields:
        if len((block + field).encode("utf-16-le")) > 7500:
            await send(bot, owner, block)
            block = tr("application_ui.continued")
        block += "\n\n" + field
    await send(bot, owner, block)
    if plan["reason"]:
        extra = []
        note = ""
        if destination(job["url"]):
            note = tr("application_ui.if_this_form_allows_autofill_open_it_in_a_sepa")
            extra = [
                [
                    Button(
                        tr("application_ui.autofill_permitted_open_chrome"),
                        callback_data="inspect:" + key,
                    )
                ]
            ]
        for name, data in zip(job["files"], (row["cv"], row["letter"]), strict=True):
            await bot.send_document(
                chat_id=int(owner),
                document=data,
                filename=name,
                caption=tr("application_ui.for_manual_submission") + plan["digest"][:12],
            )
        await send(
            bot,
            owner,
            header + note + tr("application_ui.complete_the_remaining_fields_on_the_site_reco"),
            Keyboard(
                [
                    *extra,
                    [Button(tr("application_ui.open_listing"), url=job["url"])],
                    [
                        Button(
                            tr("application_ui.i_applied_manually"), callback_data="reported:" + key
                        )
                    ],
                    [Button(tr("application_ui.cancel"), callback_data="stop:" + key)],
                ]
            ),
        )
    else:
        files = ", ".join(plan["files"].values())
        await send(
            bot,
            owner,
            header
            + tr(
                "application_ui.1_2_allow_data_transfer_to_greenhouse_0_attach",
                endpoint(job["url"]),
                files,
                deadline(row["expires"]),
            ),
            keyboard(key, [(tr("application_ui.allow_data_transfer"), "grant")]),
        )


async def callback(home, bot, owner, cb, verb, key):
    try:
        await cb.answer()
    except TelegramError:
        pass
    try:
        if verb == "form":
            await preview(home, bot, owner, key)
            return
        if verb == "submit":
            state = await asyncio.to_thread(app.dispatch, home, owner, key)
        else:
            state, job, plan, expires = await asyncio.to_thread(app.advance, home, owner, key, verb)
            if state == app.ApplicationState.READY:
                await send(
                    bot,
                    owner,
                    label(job, plan)
                    + tr("application_ui.2_2_send_a_real_application_to_the_employer_vi")
                    + ", ".join(plan["files"].values())
                    + tr(
                        "application_ui.fields_0_until_1_this_action_cannot_be_undone",
                        len(plan["fields"]),
                        deadline(expires),
                    ),
                    keyboard(key, [(tr("application_ui.send_application_now"), "submit")]),
                )
                return
        await send(bot, owner, tr(app.STATUS[state]) + " · /applications")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
        text = {
            "locked": tr("application_ui.submission_already_recorded_or_needs_verification_retry"),
            "schema": tr("application_ui.form_changed_review_it_again_in_approvals"),
            "no key": tr("application_ui.api_unavailable_reopen_the_form_for_manual"),
        }.get(str(exc), tr("application_ui.action_expired_or_form_unavailable_see_approvals"))
        await send(bot, owner, text + tr("application_ui.status_applications"))
