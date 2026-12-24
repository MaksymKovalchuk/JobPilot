# Vacancy sources

Use /sources for the configured list and /status for the last scan. A scheduled or manual scan honors the same minimum intervals. The cooldown starts at the attempt, including a failed request. A scan never submits an application.

| Source | Minimum interval | What is read |
| --- | --- | --- |
| Djinni, DOU and company boards | Each scan | General and Flutter feeds plus the configured public Greenhouse, Ashby and Lever boards |
| We Work Remotely | 1 hour | Programming RSS |
| Jobicy | 3 hours | Development feed, with additional backoff on throttling |
| Remotive | 6 hours | Software development jobs |
| [Arbeitnow](https://www.arbeitnow.com/blog/job-board-api) | 3 hours | First public API page, including office roles. Only an explicit true flag adds a remote label. |
| [Hacker News](https://github.com/HackerNews/API) | 3 hours | First 12 unique job story IDs, three item requests at once. Excludes the monthly discussion thread. Some items contain only a title. |
| [Y Combinator](https://www.ycombinator.com/jobs) | 6 hours | Listings embedded on the public landing page. This is a sample and depends on the page structure. |

A feed response is capped at 4 MB. Hacker News item responses are capped at 128 KB. The importer uses fixed hosts and does not follow external story links. A supported job link can be shown in Telegram and matched to the same URL from another source. Otherwise the card opens the Hacker News item. JobPilot prefers a direct board listing over an HN summary. Check short listings at the original source before preparing a draft.

## LinkedIn and Wellfound

Forward a single job to your private bot or use /add followed by the job title, description and direct job URL. Links alone are insufficient. Split digests first. The importer drops common forwarding headers and tracking parameters. Remove private text yourself before forwarding. No general-purpose redaction can recognize every signature or personal detail.

For example, send the following fictional listing as one message.

```text
/add Senior Flutter Developer
Remote in Spain. Flutter, Dart and REST experience required.
https://www.linkedin.com/jobs/view/123456789
```

JobPilot does not read your inbox or log into job platforms. Check /jobs and /hidden after an import. Repeated canonical links are grouped where possible. A missing or unsupported link can leave a text-only listing.
