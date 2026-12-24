# ADR 001 — Keep career policy separate from candidate evidence

Accepted in Sprint 11.5.

## Context

A person looking for Python jobs could receive Flutter vacancies and a letter about mobile apps. An existing owner may already have reviewed a draft whose exact bytes are bound to an approval. A change to search policy must never grant a skill or authorize sending a new version.

## Decision

Keep one local workspace per owner. The program still runs as a modular monolith with SQLite. Search adapters pass postings to the same ranking function for manual and scheduled intake.

- `career.py` reads role names, priorities, focus skills and title aliases from `careers.json`. Specialized tracks retain contextual rules in Python. Extra title packs are opt-in.
- `profile.py` validates private settings. `app.read` adds the active pack vocabulary to recognition only. `matching.py` credits skills documented in the profile or facts. Custom labels use escaped literal matching and stay outside model prompts.
- `insights.py` reports salary availability and a typed comparison state. `advice.py` returns requested and evidenced product tags and the native experience flag. Scoring reads those fields directly. The presentation layer owns the profile message.
- `composition.py` builds a draft in memory. A catalog with skill_keys opts into flexible sections. Catalogs without that field retain the mobile layout. `drafts.py` validates the catalog, renders files and checks the package hash. The existing approval and submission paths remain separate.
- The optional language model editor uses predefined topics only. No new topic is created from candidate text.

## Consequences

This supports multiple professions on separate installations. Sources still favor software roles. Custom role aliases require manual configuration. A change to profile facts or a template can make old drafts stale. Regenerate and review changed documents. Never bypass the hash check. Saved decisions and application history remain local.

## Checks

Run the offline suite with a temporary workspace. Include a mobile catalog, the analyst catalog, overlapping tracks, mixed currencies, a role outside software and a skill absent from the profile. Exercise duplicate submission and stale approval tests before changing delivery. Run the workflow checks in a fresh checkout before release.
