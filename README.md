# JobPilot

I built JobPilot because the same job kept appearing in several feeds, and a good technical match could still mean the wrong location or an unclear contract. Now I get a shortlist in Telegram, see what needs checking and decide whether to prepare an application.

**[How I build with agents](docs/agent-workflow.md)** · [Approval logic](src/jobpilot/applications.py) · [Concurrency test](tests/test_sprint6.py) · [Security notes](SECURITY.md)

## Try it without an account

From a source checkout on macOS with Python 3.13 and Git, run the following commands. Installation downloads dependencies. The demo itself runs offline.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.lock
./pilot demo
```

The demo imports a fictional role twice, runs the ranking and Telegram formatter, then saves the single result in a temporary SQLite database. It removes the workspace on exit. You do not need a token, CV, API key or Claude subscription.

<img src="docs/demo.png" width="430" alt="Offline Telegram preview for a fictional Flutter job. The technical match is 100% and the application score is 71 out of 100. Pay and work authorization remain unconfirmed.">

*Preview rendered from the demo message and buttons. [See the Ukrainian version](docs/demo-uk.png).* In this example the candidate covers the required technologies. Pay and work authorization are still unknown. Neither score predicts whether the candidate will get an interview.

## English and Ukrainian

The demo opens in English. Use `./pilot demo --lang uk` to preview Ukrainian. On first pairing the bot chooses Ukrainian for Ukrainian Telegram accounts and English otherwise. Existing owners keep Ukrainian until they change it.

Use `/language` to select a language, or type `/language en` or `/language uk`. The bot remembers your choice locally. It applies to new messages and interview coaching. Listings and profile evidence keep their original wording. CV and cover letter generation stays in English.

[English setup guide](docs/guide-en.md) · [Українська інструкція](docs/guide-uk.md)

## How a listing becomes an application

```mermaid
flowchart TD
    A[Public feeds and job boards] --> B[Normalize and group listings]
    B --> C[(Local SQLite)]
    C --> D[Rank skills, geography and preferences]
    D --> E[Owner reviews Telegram shortlist]
    E --> F[Local CV and letter drafts]
    E -->|Optional labels only| G[Claude coaching]
    G --> E
    F --> H{Review exact package}
    H -->|Revise| F
    H -->|Approve| I[Manual handoff or browser assistance]
    H -->|Authorized Greenhouse board| J[Separate send confirmation]
    J --> K[Recheck form and consume approval]
    K --> L[Record delivery result]
    L --> M[Track interviews separately]
```

- **Discovery** combines Djinni and DOU feeds with company boards including Greenhouse, Lever and Ashby. See [source adapters](src/jobpilot/boards.py).
- **Personalization** separates technical evidence from eligibility and missing information. [Local feedback](src/jobpilot/personal.py) adjusts ranking.
- **Drafts** use facts from the local profile. The [PDF check](src/jobpilot/documents.py) compares extracted text with the intended text.
- **Delivery** requires the owner. Chrome can fill supported fields but leaves submission to the user. Direct delivery requires a separately authorized Greenhouse integration. A normal job seeker should expect manual submission.

## Verify locally

The browser tests require Google Chrome. They run headlessly with intercepted requests and synthetic forms. The [macOS workflow](.github/workflows/checks.yml) uses the same checks.

```sh
.venv/bin/python -m pip check
.venv/bin/ruff check src tests migrations
.venv/bin/python -m pytest -q
```

For the full bot, see the [setup guide](docs/guide-en.md). Read the [data boundaries](SECURITY.md) before connecting an account. The live app uses macOS Keychain and optionally launchd. This project runs from a checkout.

## Rights

Copyright © 2026 Maksym Kovalchuk. Portfolio project, all rights reserved. See [NOTICE](NOTICE).

## Other careers

[Configure a different profession](docs/guide-en.md#configure-another-profession) using the synthetic analyst example. [Architecture decision](docs/adr-001-career-profiles.md) explains the boundary between search terms, evidence and approved documents. CI includes a coverage floor of 82%, incremental type checking for five modules, high-severity Bandit checks, a dependency audit and a Git history secret scan.
