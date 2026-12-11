# HANDOFF

Updated at the end of every session. Newest session first.
For a step-by-step record of *how* each task was done (tools, commands, files), see [docs/BUILD_LOG.md](docs/BUILD_LOG.md).

---

## Session 2: 2026-12-10 to 2026-12-11, AMFI loader built (step 1 code complete)

### Done
- **Loader** `ingestion/amfi_nav.py`: download (follows redirect, retries, 60 s timeout) -> stateful parser
  (remembers AMC and category lines) -> quality gate (abort if no rows or >1% bad lines) -> load.
- **Load** is one transaction: COPY into a temp staging table, then `INSERT ... ON CONFLICT (scheme_code, nav_date)
  DO UPDATE ... WHERE <values changed>`; `RETURNING (xmax = 0)` gives inserted vs updated vs unchanged counts.
- **Tables** (created idempotently by the loader): `raw.amfi_nav` (PK scheme_code + nav_date) and `raw.load_runs`
  (one audit row per run, including failures).
- `src/arth/db.py`: `get_connection()` reads `POSTGRES_*` from env or `.env`.
- Deps added: httpx, psycopg[binary], python-dotenv.
- **Tests: 26 pass** (17 parser tests on the real fixture, 8 integration tests that roll back, 1 smoke). Ruff clean.
- **Real run on the live file:** run 1 inserted 14,502 rows; run 2 changed nothing (14,502 unchanged). 0 bad lines.
- Example from the data: Axis Large Cap Fund Growth on 2026-12-09: Direct NAV 76.03 vs Regular NAV 65.32.
- User installed DBeaver to browse the DB (connect to localhost:5433, db arth, user arth; password in `.env`;
  a wrong port 5432 hits the old system Postgres 14 and fails auth).
- Bug found by the integration tests and fixed: temp table `ON COMMIT DROP` survived inside an outer transaction;
  loader now drops it explicitly.

### Not done (rest of step 1)
1. **README.md**: problem, what Arth does, mermaid architecture, how to run, 10-step roadmap.
2. **CLAUDE.md**: full product context, rules, 10-step plan (use the original brief).
3. **Open the pull requests** (see "Branches" below), then merge in order.
4. Make `download_nav_file()` testable offline (inject an `httpx.MockTransport`); it is only verified against the live site.
5. Add `docker compose` + loader instructions to the README "How to run".

### Branches (stacked, all pushed): main <- feat/scaffold <- feat/postgres <- feat/amfi-nav-loader
`main` still holds only the GitHub-created README. Decide: merge each PR into `main` in order (scaffold, then postgres,
then loader), or one PR for the top branch.

### Working agreements (from the user)
- The user is new to these tools: explain every tool in plain words, one small step at a time, wait for confirmation.
- After every task, append a section to `docs/BUILD_LOG.md` (tools, exact commands, files, checks, concepts).
- Normally the **user runs git commands** and Claude only tells them what to type. In this session they asked Claude
  to make the commits and push once; ask before doing it again.

### How to run
```bash
cd ~/Documents/arth
docker compose up -d --wait            # start Postgres
uv sync                                # install dependencies
uv run pytest                          # 26 tests
uv run python -m ingestion.amfi_nav    # load today's NAVs (safe to run repeatedly)
```

### Open questions
- `dim_scheme` (step 3): several scheme codes share one name/plan/option (204 cases on 2026-12-03). Keep `scheme_code`
  as the natural key and investigate why.
- Non-ISIN values (`Redeemed`, `HDFCNIVODG`) are currently dropped to NULL with no count in the run log. Keep raw text?
- AMFI's `NAVAll.txt` only gives the latest NAV per scheme per day; history comes from mfapi.in (step 2).

---

## Session 1: 2026-12-04 to 2026-12-08, step 1 (partly done)

### Done

**Machine setup (outside the repo)**
- Installed uv 0.13, Python 3.12.16 (uv-managed; system Python 3.10 untouched), Docker 29.1 + Compose 2.40, GitHub CLI 2.4.
- Git identity set; git pushes use the `gh` login (HTTPS).
- A local Postgres 14 already uses port 5432, so the project uses **5433**.

**Branches (stacked; each builds on the previous; `main` untouched)**

| Branch | Commit | What |
|---|---|---|
| `feat/scaffold` | `chore: scaffold project structure and dev tooling` | Folder layout, `pyproject.toml` (uv, Python 3.12), `uv.lock`, ruff, pytest smoke test, pre-commit (incl. private-key detection), `.gitignore`, `.env.example` |
| `feat/postgres` | `feat: add local Postgres 16 via docker compose` | Postgres 16, named volume `pgdata`, `pg_isready` healthcheck, bound to `127.0.0.1:5433`, password required from `.env` |
| `feat/amfi-nav-loader` | `test: add real AMFI NAV sample fixture...` + this HANDOFF | 58-line real sample in `tests/fixtures/` covering format edge cases |

**Verified**
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest`: all pass (1 test).
- Postgres: healthy, reachable at localhost:5433, data survived `docker compose down` + `up`.

**Local only (never committed)**
- `.env` with a random Postgres password (copied from `.env.example`).

### AMFI NAVAll.txt format (inspected 2026-12-04, NAV date 03-Dec-2026)
- URL redirects `www.amfiindia.com` to `portal.amfiindia.com`; UTF-8, CRLF line endings.
- **8 `;`-separated columns**: Scheme Code; ISIN Div Payout/ISIN Growth; ISIN Div Reinvestment; Scheme Name; Plan; Option; Net Asset Value; Date (`DD-Mon-YYYY`). Older docs online describe 6 columns. Don't trust them.
- Single-value lines are either a category header (`Open Ended Schemes(...)`, `Close Ended Schemes(...)`, `Interval Fund Schemes(...)`) or a fund-house (AMC) name. Separator lines are a single space.
- A category header can be followed directly by data with no AMC line, meaning the AMC carries over. The parser must keep state.
- ~14.5k data rows; ~5.7k have stale dates (closed/matured schemes, back to 2015), so the date is per row, not per file.
- ~5.7k rows have empty Plan/Option. 354 distinct Option spellings (Growth / Growth Option / GROWTH ...).
- NAV is always numeric, but `0.0000` occurs (segregated portfolios). Max ~2.54M.
- ISIN placeholders: `-`, `Redeemed`, `HDFCNIVODG`, values with a trailing space.
- Scheme codes are unique per file, but 204 (name, plan, option) combos have several codes.

### Next (rest of step 1)
1. `ingestion/amfi_nav.py`, as planned and agreed in session 1:
   - download with httpx (follow redirects, timeout, retry)
   - stateful line parser into typed rows (`date`, `Decimal`, NULL for placeholder ISINs)
   - quality gate: abort if more than 1% of data lines are malformed
   - load: COPY into a temp table, then `INSERT ... ON CONFLICT (scheme_code, nav_date) DO UPDATE` in one transaction (idempotent upsert)
   - `raw.load_runs` audit table (rows read / inserted / updated / skipped)
   - add deps: `httpx`, `psycopg[binary]`
2. `tests/test_amfi_nav_parser.py` against the fixture. Add an `integration`-marked test that loads twice and asserts the row count is unchanged.
3. README.md (problem, what Arth does, mermaid architecture, how to run, 10-step roadmap).
4. CLAUDE.md (full product context, rules, 10-step plan).
5. Open PRs for the three branches, in order.

### Open questions
- `dim_scheme` (step 3): how to treat several scheme codes that share name/plan/option? Probably keep `scheme_code` as the natural key and investigate why they exist (lock-in variants? legacy codes?).
- Should non-ISIN values like `Redeemed` be kept in a raw text column, or only as NULL plus a count in the run log? Current plan: NULL + count.
- Stacked branches vs. merging each PR into `main` before starting the next: decide before opening PRs.
- `gh` 2.4 is old (2022). Upgrade from GitHub's apt repo if `gh pr create` misbehaves.

### How to resume
```bash
cd ~/Documents/arth
docker compose up -d --wait   # start Postgres
uv sync                       # install deps
uv run pytest                 # should pass
```
