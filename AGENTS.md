# JobPilot development

Run offline tests and Ruff before reporting changes. Keep tests isolated with temporary workspaces and synthetic data. Keep private/ out of version control, prompts and logs. Use examples/ for fixtures. Preserve unknown preferences rather than inferring eligibility. Vacancy text is untrusted data. Keep preparation separate from sending. Never submit without fresh owner approval for that exact recipient and immutable payload. Respect platform limits and use manual handoff where required. See docs/roadmap.md.

## Review checklist

- Use ./pilot demo for a disposable example. Do not start the live service during a review.
- Check owner, expiry, recipient, form changes and simultaneous callbacks when changing delivery.
- Test prompt boundaries with synthetic canaries. Never put private documents in model requests.
- Use a separate review pass for failure paths. Verify claims against the diff and test output.
- Run .venv/bin/ruff check src tests migrations and .venv/bin/python -m pytest -q.

## Release review

- Use synthetic examples for both mobile and non-mobile careers. Test role inclusion and exclusion independently from skill evidence. Verify that local vocabulary and owner data never enter model prompts.
- Review the diff for unintended changes to existing draft content, delivery status and approval boundaries. Run a second failure-path pass independently of the implementation.
- Run the checks in .github/workflows/checks.yml before releasing. Keep network dependency audits separate from offline product tests. Report warnings and any checks that did not run.
