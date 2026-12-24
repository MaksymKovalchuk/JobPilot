import argparse
import subprocess
import sys

from alembic.util.exc import CommandError
from sqlalchemy.exc import SQLAlchemyError

from .app import ROOT, doctor, init
from .i18n import language, local, tr


def main(argv=None, home=ROOT / "private"):
    cli = argparse.ArgumentParser(description="JobPilot · local job assistant")
    cli.add_argument(
        "action",
        choices=(
            "demo",
            "init",
            "doctor",
            "scan",
            "setup",
            "run",
            "backup",
            "greenhouse-key",
            "service-on",
            "service-off",
            "service-status",
        ),
    )
    cli.add_argument("--lang", choices=["en", "uk"], default="en")
    args = cli.parse_args(argv)
    token = language.set(args.lang)
    try:
        return execute(args, home)
    finally:
        language.reset(token)


def execute(args, home):
    try:
        if args.action == "demo":
            from .demo import run

            print(run())
            return 0
        if args.action == "init":
            init(home)
        if args.action.startswith("service-"):
            from .service import manage

            if args.action == "service-on":
                doctor(home)
            print(manage(args.action, home))
            return 0
        info = doctor(home)
        if args.action == "backup":
            from .backup import snapshot

            print(tr("__main__.restore_verified_in_a_temporary_workspace_jobs", snapshot(home)))
        elif args.action == "greenhouse-key":
            import getpass

            from keyring.backends.macOS import Keyring

            from .boards import BOARDS
            from .greenhouse import SERVICE

            if not sys.stdin.isatty():
                raise ValueError("terminal required")
            board = input(tr("__main__.authorized_greenhouse_board_id")).strip()
            if board not in BOARDS["greenhouse"]:
                raise ValueError("unconfigured board")
            secret = getpass.getpass(tr("__main__.employer_s_job_board_api_key_hidden")).strip()
            if not secret or not secret.isascii() or ":" in secret:
                raise ValueError("invalid key")
            Keyring().set_password(SERVICE, board, secret)
            print(tr("main__.board_api_key_saved_in_keychain"))
        elif args.action == "scan":
            import asyncio

            from .feeds import scan
            from .queue import cards

            print(local(asyncio.run(scan(home))))
            for row in cards(home, "new"):
                print(row["title"], row["url"])
        elif args.action in ("setup", "run"):
            import fcntl

            with (home / "bot.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    print(tr("main__.jobpilot_is_already_running"))
                    return 1
                try:
                    from .bot import run

                    run(home, args.action == "setup")
                except Exception as exc:  # noqa: BLE001 - never expose Telegram URLs in tracebacks
                    print(
                        tr(
                            "__main__.telegram_0_check_the_network_and_keychain_to_c",
                            type(exc).__name__,
                        ),
                        file=sys.stderr,
                    )
                    return 1
        else:
            print(info)
    except (ValueError, OSError, SQLAlchemyError, CommandError, subprocess.SubprocessError):
        print(
            "Check private JSON, permissions (700/600), Git tracking and SQLite schema. Run ./pilot init for migrations.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
