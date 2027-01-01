# German tender buybacks

Bourse tracks issuer repurchases made by public tender. Use **Buybacks** in the research sidebar. The overview compares market and tender prices. Calendar shows dates in the issuer’s time zone. Results shows quantities and aggregate acceptance. Select a company for individual sources, revision history and the scenario calculator. A dash means unavailable or inapplicable.

## Activation

1. The backend applies [20261230155831_tender_buybacks.sql](../supabase/migrations/20261230155831_tender_buybacks.sql) atomically on startup through the existing database owner, following the watchlist migration pattern. The initial schema creates 11 private RLS tables with no public access. Keep the tender schema outside the Supabase exposed schemas. It creates no offers. The [opening date migration](../supabase/migrations/20270101163706_tender_opening_date.sql) runs on existing and new installations. It adds a nullable date for documents that state a day without a time. The [quote migration](../supabase/migrations/20270101165807_tender_market_quotes.sql) adds a twelfth protected table keyed by ISIN and feed. The previous ticker cache remains intact for rollback.
2. Keep the existing backend environment. Set a scheduler token and either administrator setting in the Render dashboard. Put the matching scheduler value in GitHub Actions repository secrets. Never prefix either with `VITE_`.
3. Deploy the backend and frontend using Bourse’s existing Render and Vercel setup. The backend installs its locked Beautiful Soup and pypdf dependencies via uv. No separate worker is necessary.
4. Trigger **Sync German tenders** in GitHub Actions to populate both feeds. The in-app admin **Refresh** only checks the direct issuer sources. Inspect the last successful sync, **Review → Recent ingestion logs**, and the official documents. Confirm that non-admin users cannot refresh, publish or see drafts.

| Setting | Location and use |
| --- | --- |
| `BUYBACK_ADMIN_EMAIL` | Optional Render bootstrap. Resolves an existing verified Supabase account once to a fixed user ID. Removing this setting and restarting disables that binding. |
| `BUYBACK_ADMIN_IDS` | Optional comma-separated Supabase Auth user UUIDs on Render. With neither admin setting, refresh and review are disabled. |
| `BUYBACK_SYNC_TOKEN` | New matching secret on Render and GitHub Actions. Generate at least 32 random bytes, e.g. with `openssl rand -hex 32`. Rotate both copies together. It can start scans, read coverage counts and write reference and news batches. It cannot approve terms. |
| `DATABASE_URL` | Existing server-only PostgreSQL connection. Also required for the CLI. |
| `SUPABASE_URL`, `SUPABASE_KEY`, `ALLOWED_ORIGINS` | Existing API authentication and origin settings. |
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, `VITE_API_BASE` | Existing public frontend configuration. The API base can be omitted for same-origin proxying. |
| `BUYBACK_TEST_DSN` | Optional local or CI test cluster with database creation permission. Never use a production connection for tests. |

To run a single import from a configured backend shell, export the database connection in the environment first.

```sh
cd backend
uv sync --frozen
uv run python -m buybacks.sync
```

[The hourly workflow](../.github/workflows/tender-buybacks.yml) uses `17 * * * *` UTC on the default branch. It wakes the existing API and posts to `/api/buybacks/scheduled`. A missing GitHub secret fails the workflow. Update both URLs if the service moves. GitHub timing and free Render availability are best effort. A five-minute cooldown and PostgreSQL advisory lock guard against overlapping starts. Runs abandoned for 15 minutes are marked failed on the next attempt. An admin refresh queues the same job in the API background. A failed or partial scan keeps the previous successful timestamp and verified records. Missing market quotes are logged separately.

GitHub may delay scheduled jobs for hours. While the Render service is awake, the backend also checks every five minutes for overdue issuer scans. It uses the same database lease and starts a catch-up scan if no scan started in the past hour. It does not keep a sleeping service awake. The broader GDELT scan runs on GitHub and resumes missed intervals when the next job starts.

## Automatic market discovery

The GitHub runner checks [ESMA FIRDS](https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files) for a new full equity snapshot. It validates every part and transforms records for active German regulated markets and multilateral trading facilities selected using [ISO 10383](https://www.iso20022.org/market-identifier-codes). The data is available free through [ESMA Registers](https://registers.esma.europa.eu/publication/legalNoticePage). Bourse filters CFI groups ES, EP, EC, EF, EM, EL and ED, removes expired records, aggregates venue codes by ISIN and counts distinct issuer identifiers. The count includes foreign issuers and depositary receipts. A German ISIN prefix does not establish domicile. The last good snapshot survives failed downloads and implausible drops.

The 26 December 2026 snapshot produced 16,226 instruments, 14,431 issuer identifiers and 758 German ISINs on 49 venue codes. This defines the monitored universe, without claiming every issuer has a tender or every security is primarily listed in Germany.

On each run the worker scans English and translated 15-minute Global Knowledge Graph batches from the [GDELT Project](https://www.gdeltproject.org/). It searches German and English headlines, matches an ISIN or a unique issuer name, and publishes **Market reports** automatically. Articles are never fetched from these links. Only the match, classification, timestamp, hash and URL are retained. The API deduplicates replayed batches, URLs and identical headlines. The first run reads the latest two hours. Listing names favor legal forms repeated across trading venues. The optional refresh_directory workflow input reprocesses a snapshot without waiting for a new publication date. Subsequent runs retry gaps inside a 48-hour window for both feeds, starting with the newest files. Use the optional workflow input `backfill_slot` for one historical UTC interval. A test case is `20261021163000` for Scherzer.

News coverage depends on indexed headlines. Issuer aliases, sites omitted by GDELT and gaps beyond the retry window can be missed. The dashboard shows both feed timestamps separately. These matches never supply trading terms. Publication of verified price, size, acceptance and deadlines uses official documents separately. No operator needs to approve each hourly run or each headline.

## Verified source coverage

The 1 January 2027 validation found 21 offers across 12 issuers, including 19 with results. Direct monitoring covers 13 issuer sites. Westag has mixed share classes. The archive starts in 2020 and remains partial.

### Automatic issuer feeds

[Approved issuer feeds](../backend/buybacks/issuers.py) bind a company and security to specific indexes. An issuer needs no previous archive record. The collector follows tender links on these pages and reads the documents at runtime. All for One also links to its own media host, restricted to the investor relations directory with a separate robots check.

| Index | Offers found | Evidence and limits |
| --- | ---: | --- |
| [7C Solarparken](https://solarparken.com/aktie.php) | 3 | The 2025 result raised the cap. Reported overall percentages are retained without estimating accepted counts. |
| [Aumann](https://www.aumann.com/investor-relations/aktienrueckkauf) | 2 | Each has separate original terms, a price increase and a result. |
| [DATRON](https://www.datron.de/de/investor-relations) | 4 | The 2020 release gives an acquired count without a tendered total. |
| [MBB](https://www.mbb.com/ir/aktie/aktienrueckkauf.html) | 1 | The closing release comes from [issuer news](https://www.mbb.com/ir/news.html). |
| [All for One](https://www.all-for-one.com/de/company/investoren/aktie/aktienruckkaufprogramme/) | 1 | Priority allotment applies. The aggregate uses actual accepted and tendered totals. |
| [Medios](https://investors.medios.group/aktie/aktienrueckkauf) | 1 | The allocation quote alone does not establish an exact accepted count. |
| [SM Wirtschaftsberatungs](https://www.smw-ag.de/investor-relations/corporate-news/) | 1 | Both the offer and the full acceptance announcement are HTML. |
| [CLERE](https://www.clere.de/clere-aktie/) | 2 | Both windows have closed. The linked pages give no matching results. No quote symbol is assumed. |

New fixed-price offers require a matching issuer, ISIN, EUR consideration, maximum shares and acceptance window. Date-only openings use the Berlin calendar day for status and are shown without a clock time. The deadline must include a time. The scanner applies terms before amendments and results, even on reverse-chronological pages. A price increase must repeat the original price, cap and ISIN and fall inside the window. A dated result without an explicit deadline must repeat the ISIN and cap and uniquely match a closing within the last 14 days of that release. A result without an ISIN requires an exact company, approved site, closing day and matching price or size. Competing versions, unresolved identities and failed downloads cannot select a winner by page order. Missing originals can be matched on a later scan. An explicitly rejected document stays rejected.

No API key or AI service is required. The scheduler reports counts and a digest over normalized public offer fields for comparison with a local replay. Prices from a live quote provider are excluded from this digest. A missing market quote leaves the premium blank and does not invalidate issuer terms.

### Fingerprinted archive

These six original offers use a separate manifest.

| Issuer and reference | Mechanism | Accepted / tendered | Aggregate |
| --- | --- | ---: | ---: |
| [TLG Immobilien, December 2020](https://www.tlg.de/tlg.de/Data%20Objects/Downloads/Aktienr%C3%BCckkauf/Mitteilung_Endgueltige_Aktienzahl_25012021.pdf) | Auction | 4,486,963 / 4,877,846 | 91.99% |
| [TLG Immobilien, February 2021](https://www.tlg.de/tlg.de/Data%20Objects/Downloads/Aktienr%C3%BCckkauf/Mitteilung_endgueltige_Aktienzahl_26032021.pdf) | Auction | 1,946,583 / 1,946,583 | 100% |
| [United Internet, February 2023](https://www.united-internet.de/fileadmin/user_upload/CN_United_Internet_AG_Endergebnis_ARP_010323.pdf) | Fixed | 13,900,000 / 27,553,147 | 50.45% |
| [Scherzer, May 2024](https://www.scherzer-ag.de/die-scherzer-aktie/aktienrueckkaufangebot-2024/) | Fixed | 2,499,980 / 2,616,105 | 95.56% |
| [Brockhaus Technologies, September 2026](https://www.brockhaus-technologies.com/de/brockhaus-technologies-ag-erfolgreicher-abschluss-des-oeffentlichen-aktienrueckkaufangebots-mit-einem-volumen-von-rund-e-90-mio/) | Fixed | 3,592,000 / 7,788,102 | 46.12% |
| [Scherzer, October 2026](https://www.scherzer-ag.de/die-scherzer-aktie/aktienrueckkaufangebot-2026/) | Fixed | 999,926 / 3,303,159 | 30.27% |

[The manifest](../backend/buybacks/archive.json) lists issuer identifiers, security and announcement references, document URLs and reviewed SHA-256 fingerprints. Offer terms and results are parsed at runtime. Only matching source versions with consistent data qualify for unattended import. Historical results create two snapshots without fresh alerts. Changed fingerprints require review and a checked manifest update before automatic verification resumes.

### Market prices

Bourse reads the [Sparcero daily MiFID II files](https://fileservice.sparcero.com/) using its [documented script interface](https://fileservice.sparcero.com/format.html). They cover completed UTC days and require no account or API key. The [provider licence](https://sparcero.com/mifid-ii-data-licence/) covers free display. Revisit licensing before charging for the data. The tracker does not scrape the exchange websites.

Each run checks the file manifest. The loader verifies byte counts and SHA-256, streams bounded archives, and caches only matches in memory by file checksum and security list. Xetra and regional exchanges including Hamburg supply the first two files. Frankfurt and Tradegate provide additional coverage when needed. All files come through a single distributor. If it is down, previously stored prices remain available for up to seven days from the original quote time.

A matching ISIN, supported venue and segment, EUR denomination, valid timestamp and positive finite price are required. The newest session wins. Within that day the last positive-volume trade takes priority over a price reported without volume. Bourse labels the latter **Indicative**. These daily observations are neither live quotes nor guaranteed closing prices. The exchange shown alongside the price is the source venue and can differ from the original offer listing.

A1OS, SMW and TLG use only these venue files. Other verified symbols may also get an intraday snapshot from the existing provider when newer. Intraday checks expire in two hours. Quotes from either feed expire after seven days even if a refresh repeats the same price timestamp. No quote means no premium. Missing symbols appear in the sync response and server log.

### Access and limits

- In addition to the eight feeds above, the tracker scans approved pages from [TLG](https://www.tlg.de/investor-relations/aktienruckkauf), [United Internet](https://www.united-internet.de/investor-relations/aktie/aktienrueckkauf/), [Scherzer](https://www.scherzer-ag.de/die-scherzer-aktie/), [Brockhaus Technologies](https://www.brockhaus-technologies.com/de/news/investoren-news/) and [Westag](https://www.westag.de/de/investor-relations/aktie/aktienrueckkauf/). Westag reports several share classes together, so its figures need separate review. For new sources, check access conditions, add the approved index and security in `issuers.py`, and test the document format.
- Direct [EQS](https://www.eqs-news.com/legal-notice/) collection is disabled. Its terms require written permission for text and data mining. The tracker can read issuer-hosted releases and copies of final notices linked by issuers. It stores extracted facts, hashes and links rather than full publications.
- The [Bundesanzeiger](https://www.bundesanzeiger.de/pub/de/start) search depended on session redirects and was unreliable during verification. No suitable public API or licensed bulk feed was established. [Deutsche Börse](https://live.deutsche-boerse.com/disclaimer) limits reuse of downloaded market data. No exchange announcement API or RSS feed with confirmed reuse rights was identified. Obtain the appropriate permissions before adding these sources. The current coverage cannot detect every German tender.
- The crawler checks robots rules, spaces same-host requests by at least two seconds, respects slower crawl limits, retries transient failures up to twice and defers rate-limited origins. It uses conditional requests, a weekly cache for pinned documents and older dated tender PDFs and a limit of 120 URLs per run. It stops starting new fetches after six minutes. HTTPS redirects must stay on the approved origin. Query URLs, scanned images, files over 5 MiB and documents requiring authentication are unsupported. PDF text extraction runs in a bounded subprocess and reads up to 24 pages. German and English patterns extract candidates without AI.
- Complete new terms on recognized issuer sites publish automatically after issuer and ISIN validation. Matching same-source replacements and consistent recent final results update automatically. Ambiguous notices, partial extracts, multiple share classes, cancellations and conflicting documents stay in review. Check for third-party acquisitions and ordinary exchange purchases. Reject those and irrelevant duplicates. Select an existing tender for amendments or results and preserve its ISIN and stable `offer_ref`. The current JSON editor merges candidate fields and shows existing terms for comparison. Check quantities, announcement date, time offsets and security class before publishing. Use null for unknowns. One review publishes one offer. Mixed-class notices may require separate source documents. Reviews are version-checked to prevent overwriting concurrent edits.
- The dashboard polls every five minutes while visible and more often during refresh. Alerts cover new tenders, openings, closing within 48 hours, extensions, price and size changes, cancellation, acceptance and final results. The latest 50 are available in the Buybacks panel. Read state is per account and browser. No email, SMS or push service is configured. Alert timing depends on successful synchronization and review.

## Data definitions and checks

Dates use the issuer zone. A German 24:00 deadline is midnight at the beginning of the next day. Year filters use announcement year, then opening or closing year. An offer with no known opening is upcoming until a known deadline passes or a result or cancellation is recorded. No retail quotas or record dates are inferred. CSV uses the listing filters across pages, capped at 10,000 rows. Market and size values use the offer currency. Future countries can supply other identifiers through offer references, IANA zones, ISO currencies and country-specific extractors. The current model requires an ISIN.

- Premium is `100 × (tender price / market price − 1)` at both auction endpoints. The comparison uses the latest snapshot even for past offers. It does not measure historical returns. The table, calculator and CSV use the same dated market snapshot. Indicative prices can differ from actual execution prices.
- The issue value is the published amount or, if absent, the maximum shares multiplied by the upper offer price. Aggregate acceptance is accepted shares divided by tendered shares, or an explicitly reported aggregate when totals are unavailable. Zero tendered shares give no calculated ratio. Individual allocations can differ.
- The calculator uses assumed fractional allocations. Investment equals shares times purchase price plus total fees. Proceeds combine accepted shares at the scenario tender price and the remaining shares at the expected exit price. Profit equals proceeds less investment. ROI divides profit by investment. Break-even purchase price is net proceeds after fees divided by shares. Break-even exit price is the investment still uncovered after tender proceeds divided by remaining shares. At full acceptance there is no exit leg. Taxes and allocation rounding are excluded.

## Tests and operations

Run the standard [CI checks](../.github/workflows/python-app.yml) and the production frontend build. The PostgreSQL integration tests create and drop randomly named temporary databases only when `BUYBACK_TEST_DSN` is set. CI provides PostgreSQL 17. Tests use synthetic documents and controlled failures. The CLI or the authenticated scheduled endpoint is the separate real-source check.

```sh
(cd backend && uv run --frozen pytest -q)
(cd frontend && npm run lint && npx tsc -b && npm run test && npm run build)
```

To pause polling, disable the workflow. Removing the server token prevents scheduler calls. Inspect the admin run log for affected URLs, HTTP status, fingerprint mismatches or failed parsing before retrying. Keep the private tables intact for rollback and auditing.

### Recurring costs

Budget **$0 additional per month** while within existing hosting, provider and automation allowances. No new AI, messaging or paid feed calls are used. Hourly scheduling targets 672–744 runs per month. [GitHub Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions) includes standard runners for public repositories. For a private repository count actual runner time against the plan, including existing workflows. [Render Free](https://render.com/docs/free) shares 750 instance hours per workspace. An always-running service alone can use 744 hours in a 31-day month. [Supabase Free](https://supabase.com/pricing) allows 500 MB database size. Monitor accumulated logs, source history, traffic and existing usage. Paid feeds, licensed redistribution, extra runner time or hosting upgrades would change the estimate.

### File map

| Area | Files |
| --- | --- |
| Market snapshots | `backend/buybacks/venues.py`, `backend/buybacks/quotes.py` |
| API integration and dependencies | `backend/main.py`, `backend/pyproject.toml`, `backend/uv.lock`, `backend/requirements.txt` |
| Tracker backend | `backend/buybacks/` with `__init__.py`, `domain.py`, `api.py`, `store.py`, `sync.py`, `sources.py`, `extract.py`, `pdf_text.py`, `archive.json`, `setup.py`, `automatic.py`, `discovery.py`, `coverage.py` |
| Navigation and dashboard | `frontend/src/ChatPage.tsx`, `frontend/src/buybacks/` with `BuybacksView.tsx`, `DiscoveryFeed.tsx`, `Details.tsx`, `Review.tsx`, `data.ts`, `buybacks.css` |
| Migration | `supabase/migrations/20261230155831_tender_buybacks.sql` |
| Tests and jobs | `backend/tests/test_buybacks.py`, `frontend/src/__tests__/BuybacksView.test.tsx`, `.github/workflows/python-app.yml`, `.github/workflows/tender-buybacks.yml` |
| Documentation and local CLI files | `README.md`, `docs/BUYBACKS.md`, `.gitignore` |
