# Using JobPilot on a Mac

Start with the [offline demo](../README.md) and read the [privacy notes](../SECURITY.md). For live use, install the dependencies in the checkout as shown in the README. Git, Python 3.13 and macOS Keychain are required. Use a separate Telegram bot for this checkout.

## Pair your account

1. Run `./pilot init` and `./pilot doctor`. Initialization copies examples into a private local workspace. Replace the sample fields in `private/profile.json` and `private/preferences.json` with your own. For document preparation, use `examples/resume.json` as the template for `private/resume.json`. Keep private files at mode 600 and the directory at 700. Never edit the tracked examples with real data.
2. Create a bot with `/newbot` in [BotFather](https://t.me/BotFather). Run `./pilot setup` and paste the token at the hidden prompt. Do not put it in a command, screenshot or Git file.
3. Open the one-time link yourself within ten minutes. Tap Start. Whoever redeems the link first becomes the owner. Keep the terminal open during manual use. Stop with Ctrl+C and restart with `./pilot run`.
4. Use `/language en` or `/language uk`. The choice persists across restarts. The interactive `/language` menu offers the same options.

## Review and track roles

| Goal | Telegram commands |
| --- | --- |
| Refresh or add a listing | `/scan`, `/sources`, `/add` |
| Review results | `/jobs`, `/saved`, `/hidden`, `/top` |
| Check matching and feedback | `/profile`, `/gaps`, `/tuning` |
| Control automatic updates | `/schedule`, `/pause`, `/resume`, `/status` |
| Review a draft | `/draft`, `/answer`, `/edit`, `/review` |
| Manage approvals and outcomes | `/approvals`, `/applications`, `/stats` |

A scan never submits an application. Review the recipient, every answer and both PDF files. Local approval covers that specific package. Editing it invalidates the approval. For manual applications check the site yourself, then record the outcome. Chrome assistance requires separate consent before filling fields. The employer can receive form data as soon as it is filled. An unknown delivery outcome requires an independent check before any further action.

Claude coaching is optional. It requires a configured Claude CLI and may incur costs. The local ranking and demo work without Claude.

## Background operation

Use only one live checkout per macOS account. After pairing, stop the manual process before running `./pilot service-on`. Check `./pilot service-status` or use `./pilot service-off`. Scheduled work requires an awake, connected Mac. The daily shortlist uses Madrid time. Use `./pilot backup` for a local backup and verification. Protect backups like the original workspace.
