# JobPilot

I built JobPilot because the same job kept appearing in several feeds, and a good technical match could still mean the wrong location or an unclear contract. Now I get a shortlist in Telegram, see what needs checking and decide whether to prepare an application.

**[How I build with agents](docs/agent-workflow.md)** · [Approval logic](src/jobpilot/applications.py) · [Concurrency test](tests/test_sprint6.py) · [Security notes](SECURITY.md)

## Try it without an account

From a source checkout on macOS with Python 3.13 and Git, run the following commands. Installation downloads dependencies. The demo itself runs offline.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements.lock
./pilot demo
```

The demo imports a fictional role twice, runs the ranking and Telegram formatter, then saves the single result in a temporary SQLite database. It removes the workspace on exit. You do not need a token, CV, API key or Claude subscription.

<img src="docs/demo.png" width="430" alt="Offline Telegram preview for a fictional Flutter job. The technical match is 100% and the application score is 71 out of 100. Pay and work authorization remain unconfirmed.">

*Preview rendered from the demo message and buttons. [See the Ukrainian version](docs/demo-uk.png).* In this example the candidate covers the required technologies. Pay and work authorization are still unknown. Neither score predicts whether the candidate will get an interview.

## English and Ukrainian

The demo opens in English. Use `./pilot demo --lang uk` to preview Ukrainian. On first pairing the bot chooses Ukrainian for Ukrainian Telegram accounts and English otherwise. Existing owners keep Ukrainian until they change it.

Use `/language` to select a language, or type `/language en` or `/language uk`. The bot remembers your choice locally. It applies to new messages and interview coaching. Listings and profile evidence keep their original wording. CV and cover letter generation stays in English.

[English setup guide](docs/guide-en.md) · [Українська інструкція](docs/guide-uk.md)

## Architecture

JobPilot runs as a modular monolith on one Mac. Each installation has one Telegram owner and a private SQLite database. You can change careers without editing Python. [Try a data analyst profile](docs/guide-en.md#configure-another-profession) or see [the architecture decision](docs/adr-001-career-profiles.md).

```mermaid
flowchart TD
    Feeds[Scheduled public feeds] --> Normalize[Validate and normalize listings]
    Alerts[Owner forwards a job] --> Normalize
    Rules[Career tracks and title packs] --> Filter[Filter by role]
    Prefs[Local preferences] --> Filter
    Normalize --> Filter
    Filter --> Queue[(SQLite queue and source IDs)]
    Queue --> Reports[Local reports and skill gaps]
    Reports --> Telegram
    Queue --> Score[Evaluate skills and hiring constraints separately]
    Facts[Local profile and verified facts] --> Score
    Feedback[Local feedback] --> Rank[Rank recommendations]
    Score --> Rank
    Rank --> Telegram[Owner reviews shortlist]
    Telegram -->|Optional public labels only| AI[Claude coaching]
    AI --> Telegram
    Telegram --> Compose[Compose CV and letter]
    Catalog[Local resume catalog] --> Compose
    Compose --> Check[Render PDFs and verify extracted text]
    Check --> Review{Approve exact package}
    Review -->|Revise| Compose
    Review -->|Manual| Manual[Owner submits or uses assisted fill]
    Review -->|Authorized Greenhouse board| Confirm[Separate send confirmation]
    Confirm --> Gate[Recheck form and consume approval]
    Gate --> Receipt[(Delivery record)]
    Manual -->|Owner reports outcome| Receipt
    Receipt --> Progress[Track interviews separately]
```

| Component | Responsibility |
| --- | --- |
| [Discovery](src/jobpilot/discovery.py) and [company boards](src/jobpilot/boards.py) | Fetch fixed public endpoints. Forwarded job links are never fetched by the importer. |
| [Career policy](src/jobpilot/careers.json) and [routing](src/jobpilot/career.py) | Select which titles to consider. Recognizing a skill does not establish experience. |
| [Matching](src/jobpilot/matching.py) and [personal ranking](src/jobpilot/personal.py) | Compare requirements with evidence and apply preferences. Unknown hiring conditions remain open. |
| [Composition](src/jobpilot/composition.py) and [drafts](src/jobpilot/drafts.py) | Select facts in memory, render English documents and bind review to the exact content. |
| [Delivery](src/jobpilot/applications.py) | Require explicit authorization. Browser assistance leaves submission to the owner. Direct delivery requires a separately authorized Greenhouse integration. |

## Sources

| Intake | Coverage |
| --- | --- |
| Automatic | Djinni, DOU, We Work Remotely, Remotive, Jobicy, Arbeitnow, Hacker News job stories and the Y Combinator jobs landing page |
| Company boards | 27 Greenhouse, 39 Ashby and 6 Lever boards |
| Forwarded alerts | LinkedIn and Wellfound via Telegram. Send one listing with its title, description and direct URL. No mailbox connection or account login is required. |

See [source limits and update intervals](docs/sources.md). The list reflects configured sources. Availability and the number of matching jobs vary.

## Career reports

Use `/daily` and `/weekly` for current results. Compare tracks with `/tracks` and check unconfirmed requirements using `/skills` or `/skills ai_native`. The [report engine](src/jobpilot/reports.py) uses local records without sending a profile or job description to a model. See [how periods and counts work](docs/guide-en.md#career-reports).

## Verify locally

The browser tests require Google Chrome. They run headlessly with intercepted requests and synthetic forms. The [macOS workflow](.github/workflows/checks.yml) uses the same checks.

```sh
.venv/bin/python -m pip check
.venv/bin/ruff check src tests migrations
.venv/bin/python -m pytest -q
```

Pushes and pull requests run the full test suite once on Apple Silicon with an 82% coverage minimum, Ruff, Bandit and Gitleaks. Use **Actions → Offline checks → Run workflow** before a release to include Intel, mypy and the dependency audit. Tags starting with `v` run the same full checks. See the [dependency audit policy](SECURITY.md#dependency-audit).

For the full bot, see the [setup guide](docs/guide-en.md). Read the [data boundaries](SECURITY.md) before connecting an account. The live app uses macOS Keychain and optionally launchd. This project runs from a checkout.

## Rights

Copyright © 2026 Maksym Kovalchuk. Portfolio project, all rights reserved. See [NOTICE](NOTICE).

## Local storage

The bot runs weekly maintenance while active. Use /storage for disk usage and process memory, /health for diagnostics and /cleanup for a manual preview. See [retention and recovery](docs/guide-en.md#local-storage) or [зберігання даних](docs/guide-uk.md#локальні-дані).

## Local recommendations and search

Use Start → Search → Search by meaning, or try `/find building payment apps`. Select **Similar** on a current or saved card. The shortlist and daily digest share the same ranking. Existing eligibility and approval rules still apply.

Optional setup on macOS with Python 3.13 uses `.venv/bin/python scripts/install_semantic.py`. It installs the multilingual MiniLM encoder in a separate environment and verifies the downloaded files. Inference runs locally. See [how ranking works](docs/guide-en.md#semantic-search).

## Localization

Telegram and the CLI share [English](src/jobpilot/locales/en.json) and [Ukrainian](src/jobpilot/locales/uk.json) catalogs. The [localization guide](docs/localization.md) explains how to add a message, preserve historical records and run the same checks as CI.

## Dependency checks

GitHub Actions audits the application, quality tools and optional encoder every Monday at 07:17 UTC, on manual runs and on version tags. Weekly checks include mypy and security scans. Package installs verify SHA-256 hashes. See [reviewing dependency updates](SECURITY.md#updating-a-dependency).
