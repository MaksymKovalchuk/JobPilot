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

Use only one live checkout per macOS account. After pairing, stop the manual process before running `./pilot service-on`. Check `./pilot service-status` or use `./pilot service-off`. Scheduled work requires an awake, connected Mac. Reports use the profile timezone, which defaults to Europe/Madrid. Use `./pilot backup` for a local backup and verification. Protect backups like the original workspace.

## Career tracks

Use /profile to see active tracks by priority. Set the "tracks" array in your local preferences.json to any subset of the keys below. An empty array keeps the original search.

- Highest priority — mobile_product, ai_native, ai_automation, product.
- High priority — flutter, agents, founding.
- Medium priority — python, lead, solutions.

A vacancy can match multiple tracks. The primary track has the most verified core skills, capped at two. Priority breaks ties. Open the details for other matching tracks. The percentage measures coverage of recognized requirements. Using MCP tools and building MCP servers count as separate skills. Sending an application still requires explicit approval.

## Configure another profession

The mobile example is one preset. For a complete alternative see [analyst profile](../examples/analyst-profile.json), [preferences](../examples/analyst-preferences.json) and [resume](../examples/analyst-resume.json). Use the matching three files as templates in a fresh private workspace. Remove the analyst- prefix there. Keep real data out of examples.

1. Enter titles in `roles`. Add `exclude_titles` for unwanted phrases. Use `mobile_fallback` set to false to disable mobile expansion. Without this setting the bot detects mobile roles and tracks. A junior or intern title needs an explicit matching role.
2. Optional `packs` include backend, frontend, qa, design and analytics. Keep only the desired `tracks` and `packs`. A pack expands the vocabulary and eligible job titles. Only skills and facts count as experience. Add literal terms in `vocabulary` for other professions. One- and two-character terms are case sensitive.
3. Use an IANA timezone such as UTC for the daily digest. Existing workspaces default to Europe/Madrid. Onsite work requires the onsite mode. For additional USD and EUR targets, comparisons require a matching currency, pay basis and compatible time unit. Unsupported combinations stay unconfirmed.
4. For flexible English documents, list skill fact IDs in `skill_keys`. Optionally list project fact IDs in `project_keys`. Use the analyst example for required facts. Only include claims you can verify. Omitting skill_keys selects the original mobile template.
5. Restart the bot after editing, then check /profile and /jobs. Use /add for a description from outside the existing feeds.

## Source coverage

Use /sources to see company boards and /status to check recent scans. Arbeitnow and Hacker News are checked at most every three hours. Y Combinator is checked at most every six hours. For LinkedIn and Wellfound, forward one listing at a time with personal details removed. See [the complete source guide](sources.md) and [architecture](../README.md#architecture).

## Career reports

| Command | Period and purpose |
| --- | --- |
| /daily | Current local day |
| /weekly | Seven calendar days including today |
| /daily previous | Yesterday |
| /weekly previous | Last completed Monday through Sunday |
| /tracks | Roles, rated sample size, mean technical match and common gaps over 30 calendar days including today |
| /skills | Top ten unconfirmed requirements in the same 30-day period |
| /skills ai_native | Filter to one active primary track. Use /tracks for available keys. |
| /tuning | Enable or disable each delivery independently |

At 09:00 the bot combines yesterday’s totals with the current /top shortlist. On Mondays at 10:00 it reports on the previous week. The local profile timezone applies. The Mac must be awake and connected. Catch-up runs before 21:00 on the same day for daily reports and through Sunday for the weekly report. /pause suspends both. A manual preview never uses up a scheduled delivery. An uncertain delivery is not repeated automatically.

The raw listing total includes repeat scans. Counts by role include manual imports and use the first local discovery date of each recognized job family. Hidden roles and zero-priority matches are excluded. Saved and skipped jobs stay in the sample. Regional grouping uses a heuristic and can miss or merge similar postings. A listing counts under one primary track. A report combines current skill evidence with the last recorded priority, so it can change after a profile update.

Technical averages exclude unrated roles. Salary medians require three or more explicit comparable amounts per track in the target currency, pay basis and period. Closed ranges use the midpoint. Skill shares use all counted roles in the selected group. The bot highlights a sole unconfirmed requirement only on rated matches with at least two confirmed items. Short descriptions may omit important requirements. Check the original before changing your profile. /gaps keeps the older sample of new and saved jobs. Report commands run locally without a paid model call.

## Local storage

The bot checks two minutes after startup and hourly thereafter. Maintenance runs when seven days have passed since the last successful run, or on the first check. /pause also pauses automatic maintenance. /cleanup previews a manual run. Only the owner can confirm it within ten minutes. The bot checks the plan again before applying it.

- After 24 hours, remove recognized temporary files. The weekly cleanup removes embedding cache files older than 30 days.
- After 30 days, remove untouched generated draft packages. Keep saved jobs, review drafts, edits, approvals, applications and uncertain deliveries.
- After 60 days, archive skipped jobs and keep their source keys. After 90 days without updates, archive other eligible listings. Retain IDs and feedback so old buttons cannot target new jobs. Roll scans older than 90 days into totals.
- Before modifying job data, scan history or drafts, create and test a local snapshot. Keep the latest five verified snapshots and leave unverifiable ones alone.

/storage measures private files and process RSS. /health shows SQLite space available for reuse. Database files may stay the same size. Fetching uses five concurrent slots and drops non-matches per feed. There is no fixed memory cap.

After an automatic failure, inspect /health and free disk space. If private/.maintenance-* exists, stop the service and preserve the folder. Its paths mirror private/. Compare with the live files and the latest verified snapshot before restoring missing files. Move the stage outside private/ after reconciliation. Restart and confirm /cleanup to resume automatic maintenance.

## Telegram menu

The five shortcuts are /start, /top, /jobs, /saved and /applications. Open /start for Search, Reports or Settings. In Settings you can pause auto-search or select System to check storage. All existing typed commands still work.

## Semantic search

In /start select Search → Search by meaning. Reply to the prompt within five minutes, or use `/find mobile banking and payments`. A new prompt invalidates the old one. **Similar** compares a new or saved job with other job families. Search returns up to five results from up to 200 eligible, grouped recommendations seen in the past 14 days. It uses the same score, status and application filters as /top. Use /jobs to see other new jobs. Verify pay, location and other constraints on the job card.

The daily report and /top use the same order. When learning is on, similarity to enabled career tracks and up to five saved examples can add up to six points for ordering only. Displayed profile scores stay unchanged. Disable learning under Settings → Preferences to stop personalized reordering. Manual search still works.

Install with `.venv/bin/python scripts/install_semantic.py` from the project root. The optional [multilingual MiniLM model](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2) and tokenizer use pinned hashes. The worker runs on CPU with a 30-second budget, then exits. It uses up to 128 tokens per title and description excerpt, so it can miss details further down the listing. If unavailable, the bot keeps profile ranking and labels keyword search results.

Telegram handles the messages. JobPilot sends no search text to an external model and does not persist queries. The local cache holds up to 4,096 vectors for listings and standard career tracks. Model files live inside .venv/semantic, separately from the private data counted by /storage.
