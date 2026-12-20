# Private job discovery — Milestone 3

Implementation branch: `codex/discovery`. No collector repository or hosted site
is created by this change. Discover is local metadata browsing; only selected
jobs enter the existing JD fetch/analysis queue. No automatic tailoring/applying.

## Collector contract

The self-contained JSON Schema is `tailor/discovery/feed-v1.schema.json`.
Validate the manifest, sources, listing, shard, or recent envelope against the
corresponding named definition, or the root union. It uses Draft 2020-12; enable
format validation. Pydantic runtime models in `tailor/discovery/models.py` enforce
UTC timestamps and additional cross-record constraints during snapshot loading.

Release: private `sanketmuchhala/job-posting-feed`, tag `latest-feed`. Flat assets:
`v1-manifest.json`, `v1-sources.json`, `v1-recent.json`, and
`v1-jobs-<shard>-<full-lowercase-sha256>.json`.

Manifest fields: `schema_version: 1`, `snapshot_id`, UTC `generated_at`,
`listing_count`, `sources`, `recent`, `shards`. Each asset descriptor contains
`name`, `sha256`, `bytes`, `count`. Hash/size refer to exact uncompressed JSON
bytes. Source/recent envelopes share the manifest snapshot and generation time.
Shard envelopes contain `schema_version` and `listings`, at most 1,000 records.
Listing IDs must be unique across shards; source references and recent IDs must
resolve. Publish supporting assets first and manifest last. Preserve the previous
manifest's hash-named shards across the publication transition. Never mutate a
hash-named asset in place. The reader retries an inconsistent snapshot once.

Listing facts are metadata only: company/title/locations/work model/categories,
career level, source dates and precision, observed timestamps, source IDs/URLs,
posting URL, listed-in-source state, and source-reported sponsorship evidence.
Do not put JDs, resume text, tokens, or private scores into feed records. A source
listing disappearing does not mean the employer has closed the job.

## Configuration

Set `FEED_GITHUB_TOKEN` in local `.env` and restart. Use a fine-grained token with
Contents read permission on the feed repo. The backend retrieves release metadata,
paginates the assets API, then downloads by asset ID using octet-stream Accept.
Authorization is stripped on cross-host redirects; the frontend receives no token
or signed URLs. A missing/inaccessible release remains a usable unavailable state.

Development overrides, in precedence order:

1. `FEED_MANIFEST_PATH=/absolute/path/v1-manifest.json`: adjacent local assets.
2. `FEED_MANIFEST_URL=https://host/path/v1-manifest.json`: adjacent HTTPS assets.
3. Private GitHub Release.

Overrides never use the GitHub token. No runtime dependencies were added.
Generate a synthetic offline snapshot from the checkout (run `uv sync` first
in a new worktree to install its environment):

```sh
python -c 'from pathlib import Path; from tests.discovery.test_discovery import fixture; fixture(Path("/tmp/resume-feed"))'
FEED_MANIFEST_PATH=/tmp/resume-feed/v1-manifest.json .venv/bin/tailor serve --open
```

## Local API and storage

- `GET /api/discovery/jobs`: `q`, `category`, `career_level`, `work_model`, `source`,
  `sponsorship`, `posted_after`, `page` (1+), `page_size` (1–100).
- `GET /api/discovery/sources`: source health plus refresh/availability state.
- `POST /api/discovery/refresh`: 202, refreshes in the background.
- `POST /api/discovery/import`: `{ "listing_ids": ["jobright:example"] }`;
  returns `created`, `existing`, `rejected`, each with listing ID and job ID/reason.
  Requires an imported master; accepts 1–100 distinct IDs. No master is needed
  for browsing. Imported jobs have `tailor_after=False`.

Three additive tables: `discovery_state`, `discovery_listings`,
`discovery_job_map`. Existing schemas, master content, and legacy are unchanged.
A snapshot replaces the cache in one transaction only after validation. Failures
preserve previous data. Successful fetches cache for 15 minutes; failed automatic
attempts also cool down for 15 minutes. Manual refresh bypasses the interval.
Refresh requests coalesce within the local application process.

Imports acquire a SQLite write transaction, map IDs atomically, reuse existing
canonical URLs, and enqueue only after commit. Deleted applications can be
explicitly reimported. Imported source context survives a `needs_paste` response;
use Jobs → Paste posting to continue without reimporting.

## Verification and limits

A real probe of `https://jobright.ai/jobs/info/6ab2d4658254c44790e579c6`
returned `needs_paste` after ConnectError in this sandbox, with and without browser
fallback. That validates graceful connection failure, not live JSON-LD/HTML
accessibility. The ordinary fetcher remains the single JD reader.

Run `python -m pytest tests/discovery/` and `ruff check`.
Browser/LibreOffice checks need an environment permitting those processes.
No external service is contacted by fixture/MockTransport tests. Source failures,
invalid schema/hashes, and unavailable credentials appear as a sanitized error;
raw HTTP exceptions containing signed URLs are not exposed.


## Results in this environment

- New discovery suite: 26 passed; one browser test skipped because Chromium
  cannot launch in this sandbox.
- Focused discovery + ATS audit + JD-fetcher run: 119 passed, one browser skip.
- Full repository suite: 399 passed, 15 failed, 16 skipped. All failures are the
  existing LibreOffice PDF-creation/font failures also observed before this work;
  no discovery tests fail. The full log is `/tmp/customize-discovery-full-tests.log`.
- Ruff, JavaScript syntax checks, and diff whitespace checks pass.
- Browser interaction and real Jobright JD access still require verification in
  a host environment permitting Chromium/network access. No claim of those checks
  passing is made here.

The changes remain in the isolated worktree for review, without a commit: the
repository workflow requires green pytest + Ruff before committing, and the full
suite cannot be green under the current renderer/font restrictions.
