# Security and privacy

JobPilot is a single-owner application for a trusted Mac. Treat anyone who can edit the checkout or read your user account as trusted. Use the offline demo for evaluation.

| Boundary | Data and controls |
| --- | --- |
| Local files | The profile, answers, CV, SQLite history, backups and generated documents belong under `private/`. Filesystem permissions limit access. JobPilot does not encrypt this directory. Keep it out of shared and synced folders. |
| Credentials | macOS Keychain holds the bot token and any separately provisioned board credentials. Protect the one-time Telegram pairing link. The first person who redeems it can become the owner. |
| Telegram | Job cards, messages and requested application files pass through Telegram. Treat messages and screenshots as sensitive. |
| Claude | Optional writing and coaching use fixed instructions and selected topic or skill labels. These can reveal professional interests. The local CLI runs in a temporary directory with tools off. The model provider still receives the prompt. |
| Employer sites | Fetching a listing contacts its host. A browser can disclose filled data to page scripts before submission. Proceed only on a verified site and only if its terms permit it. |
| Delivery | The dispatch path rechecks the form, consumes the grant before sending and blocks automatic retries after uncertainty. Confirm the outcome independently. Never use a board key without authorization. |

## Before sharing changes

Review staged files and commit metadata. Ignore rules cannot remove previously committed data. Keep personal examples, account identifiers, logs and developer settings out of commits. Never publish a working directory archive. Run these checks with Gitleaks 8 and pip-audit installed separately.

```sh
git diff --cached --stat
gitleaks git --redact --log-opts=--all .
.quality/bin/python scripts/check_dependencies.py
```

The pinned environment includes Pillow through ReportLab. [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) affects ImageMath. JobPilot generates text PDFs and does not call ImageMath. Recheck the advisory when updating the lock or adding image processing.

If credentials may have leaked, revoke them first. Contact the repository owner privately with a redacted report. Keep real application data and credentials out of public issues.

## Dependency audit

The CI audit reports CVE-2026-137940 for Pillow 13.0.0 as a warning only while the advisory has no fixed version. JobPilot renders text PDFs and has no direct ImageMath calls. Reassess before adding image processing. A published fix, any other finding or an incomplete audit blocks this check. Keep the runtime lock separate from development tooling.


The independent Linux audit runs on version tags, manual dispatch and Mondays at 07:17 UTC. Dependabot is disabled. There are no automatic changes to project files or installed environments. CI audits all three manifests and fails if a package is missing, skipped or reported at a different version.

## Updating a dependency

1. Review the upstream release and advisory. Change the exact pin in the affected manifest and remove the old hashes for that pin. Include any new transitive requirements. Keep the application, quality tools and optional encoder in separate environments.
2. From the project root, run `.venv/bin/python scripts/lock_hashes.py requirements.lock` for the application. Substitute `requirements-quality.txt` or `requirements-semantic.txt` for the other environments. This command reads PyPI metadata and rewrites the selected manifest. Inspect the diff before installing. Never regenerate hashes automatically in CI.
3. Use a clean Python 3.13 virtual environment and install with `python -m pip install --require-hashes --only-binary=:all: -r requirements.lock`. Use the selected filename and run `python -m pip check`. Hashes cover released macOS wheels and platform-independent wheels. The quality manifest also includes Linux x86-64 wheels for CI. They detect changed downloads after review. They cannot establish that the original release was trustworthy.
4. Run `.quality/bin/python scripts/check_dependencies.py` and the offline suite. The quality environment uses the same install flags with `requirements-quality.txt`. The optional encoder currently requires Apple Silicon on macOS. CI verifies the optional environment on Apple Silicon when the encoder, its dependencies, installation scripts or workflow change. If the base revision is unavailable, CI runs the check. Manual runs and version tags verify it unconditionally on Apple Silicon. The Monday schedule runs the independent Linux audit and macOS static checks. It skips the full test suite. Use a manual run to check dependency advisories before merging a dependency update.

When a fix for the Pillow advisory appears, update the pin, verify the PDF and consent tests, then remove the exception and its tests. Never dismiss the advisory solely to obtain a green build.
