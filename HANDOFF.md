# HANDOFF

Updated at the end of every session. Newest session first.
For a step-by-step record of *how* each task was done (tools, commands, files), see [docs/BUILD_LOG.md](docs/BUILD_LOG.md).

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
