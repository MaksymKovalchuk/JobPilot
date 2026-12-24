# Localization

JobPilot selects English for the CLI by default. Pairing a Telegram account uses the Telegram language code and falls back to English. Existing owners keep their language across restarts. Use /language to switch.

## Adding a message

1. Choose an English ID such as `application.status.preview`. Keep the ID stable when editing the wording.
2. Add the matching entry to `src/jobpilot/locales/en.json` and `uk.json`. Use identical placeholder numbers, conversions and format specifications in both languages. Translate a complete sentence before inserting dynamic values.
3. Call `tr()` when rendering. Keep callback data, filter reasons and state transitions independent of the rendered text. A missing Ukrainian message falls back to English.
4. Preserve employer questions, user answers, source excerpts and document text verbatim. Escape untrusted values before including them in Telegram HTML.

## Existing records

SQLite stores application and approval states as short codes. Python string enums use those same values. The application view maps them to catalog IDs. Employer labels in new pending items have their own field to prevent accidental translation.

Historical scores, some matching labels in approved packages and scan summaries use a fixed textual format. The compatibility dictionary in `locales/legacy.json` preserves these values. Keep its entries stable. Change current UI copy in the two language catalogs. The score writer uses a context-local storage format, so a concurrent Telegram request can switch languages without changing the stored result.

Old feedback and recommendation tags are normalized together when read. A migration or a rewrite of existing packages is unnecessary. Ukrainian terms in source parsers are intentional. They identify posting language, locations, pay periods and required skills.

## Verification

Run the focused checks from the project root.

```sh
.venv/bin/python -m pytest -q tests/test_i18n.py tests/test_sprint136.py
.venv/bin/python -m pytest -q tests/test_sprint6.py tests/test_sprint9.py
./pilot demo --lang en
./pilot demo --lang uk
```

The first command runs as a separate GitHub Actions step. The full offline suite also checks consent, stale packages, feedback weights and rendering in both languages.
