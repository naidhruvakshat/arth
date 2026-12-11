# Build Log: what we built, how, and with what

A plain-language record of the project.
- **Part 1: The big picture.** What Arth is, how the whole system works, and why we use branches. Read this first.
- **Part 2: Task log.** For every task: the **tools** used, the **exact commands**, the
  **files** created (with what each line is for), how it was **checked**, and the **concepts** behind it.
  Updated after every task. Newest task at the bottom.

---

# Part 1: The big picture

## What we're building and why

Many Indians invest in mutual funds through a **regular plan**. A regular plan quietly pays the
agent a commission every year, taken out of the investor's money. The same fund also comes as a
**direct plan** with no commission. Over 10-20 years the difference adds up to lakhs of rupees,
and most people never notice.

**Arth** is a website where an investor uploads their fund statement and sees, in rupees:
- how much commission they're paying,
- how much they'd save by switching to direct plans,
- whether their funds secretly own the **same stocks** ("overlap": less diversification than they think),
- how concentrated their money is in a few stocks or sectors,
- and an **AI assistant** they can ask questions like "how much did I lose to commissions last year?"

Arth only shows facts and explains them. It **never gives buy/sell advice**, because recommending
investments in India requires SEBI registration.

### A running example: Priya
> Priya has ₹10 lakh in two **regular** plans bought through her bank's agent: *Axis Bluechip Fund*
> and *Mirae Large Cap Fund*. She thinks she's diversified and paying nothing extra.

**Illustrative maths:** ₹10 lakh growing at **12%** a year for 20 years becomes about **₹96.5 lakh**.
At **11%**, because about 1% goes to commission, it becomes about **₹80.6 lakh**. That's roughly
**₹16 lakh lost** to a fee she never saw a bill for. Showing this is Arth's core job.

## How it works: an assembly line

Raw public data comes in at the top, and answers for the investor come out at the bottom.

```mermaid
flowchart TD
    A["1. Public fund data<br/>AMFI prices, mfapi.in history, AMC holdings"] --> B["2. Loaders (Python)<br/>download, read, save"]
    B --> C["3. Postgres warehouse (Docker)<br/>stores everything"]
    C --> D["4. Analysis tables (dbt)<br/>commission cost, overlap, returns"]
    D --> E["5. Website + AI assistant<br/>investor uploads statement, asks questions"]
```

Around the line, later steps make it **run itself and stay reliable**:
- **Airflow** runs the loaders every day.
- **GitHub Actions** tests every change automatically.
- **Docker + Terraform + AWS** put it on the internet.
- **BigQuery** is a cost/speed comparison against Google's cloud warehouse.

The 10-step, 30-day plan builds these stages one after another.

### Stage 1: public data sources (the raw materials)

| Source | What it gives | How often | Question it answers |
|---|---|---|---|
| **AMFI NAV file** (amfiindia.com) | Today's price (**NAV**) for every fund in India, about 14,500 fund variants | Daily | What is each fund worth today? |
| **mfapi.in** | Full price **history** of any fund | On request | How has this fund done over 5-10 years? |
| **AMC monthly portfolios** | The **list of stocks** each fund owns, and how much | Monthly | Which companies is my money actually in? |

- **AMFI** = Association of Mutual Funds in India, the industry body. Fund companies report prices to it daily.
- **NAV** = Net Asset Value, the price of one unit of a fund (like a share price).
- **AMC** = Asset Management Company, a fund company like Axis or Mirae. SEBI requires them to publish holdings monthly.
- AMFI lists **both versions** of each fund (Regular and Direct) with separate prices. Comparing them over time reveals the commission.

A fourth input is private: the investor's own **CAS** (Consolidated Account Statement), a PDF from
**CAMS** or **KFintech** (the two companies that record who owns which fund units). The investor
uploads it themselves. We never collect anyone's data on our own.

### Stage 2: the loader (the first machine)

One Python file per source, starting with `ingestion/amfi_nav.py`. It runs daily and does three jobs:

1. **Download** `NAVAll.txt`. Retry if the site is slow; fail with a clear error if it's down.
2. **Parse** (read) messy text into clean, typed rows. This real line:
   ```
   148304;INF090I01VZ8;-;Franklin India Credit Risk Fund...;Direct Plan;Growth;0.0000;03-Dec-2026
   ```
   becomes one row: `scheme_code=148304, isin=INF090I01VZ8, plan=Direct Plan, option=Growth,
   nav=0.0000, nav_date=2026-12-03, amc=Franklin Templeton Mutual Fund, category=Debt Scheme - Credit Risk Fund`.
   - `amc` and `category` aren't on the line. They come from title lines above it, so the parser
     remembers the last title it saw (**state machine**).
   - Dates become real dates; junk ISINs (`-`, `Redeemed`) become empty (NULL).
   - **Safety stop:** if more than 1% of lines don't make sense, load nothing (the format probably changed) (**data quality gate**).
3. **Save** into the table `raw.amfi_nav`:
   - Each row is identified by *(scheme code + date)*: update if it exists, add if not. Running it
     10 times a day still gives exactly one row per fund per day (**idempotency / upsert**).
   - Rows go into a temporary table first, then merge in one move, so a crash leaves nothing half-written (**transaction**).
   - Every run writes a diary line to `raw.load_runs` (rows read, new, changed, skipped) (**lineage / auditability**).

### Stage 3: the Postgres warehouse in Docker (built in Task 2)

- **Postgres** is a database: it stores data in **tables** and answers questions written in **SQL**,
  e.g. `SELECT nav FROM raw.amfi_nav WHERE scheme_code = 148304;`
- **Docker** runs it inside a sealed box (container): one command to start, easy to wipe and rebuild,
  and the same version on every machine.

| Setting | Everyday analogy | What it does |
|---|---|---|
| `image: postgres:16` | The model of the appliance | Official Postgres version 16 |
| **Volume** `pgdata` | An external hard drive plugged into the box | Data lives outside the box, so replacing the box loses nothing |
| **Port** `127.0.0.1:5433` | The door into the box | Programs connect through door 5433, from this laptop only |
| **Healthcheck** | Knocking to ask "are you open yet?" | Other programs wait for "healthy" before connecting |

How the warehouse is organised. A **schema** is a folder for tables:
- `raw`: data exactly as downloaded (only loaders write here).
- `staging` / `marts`: clean, organised tables that dbt builds from `raw`.
- The AI assistant later gets a **read-only** login: it can look, never change or delete.

### Stage 4: analysis tables with dbt (step 3)

Raw data is accurate but not useful as-is. **dbt** (data build tool) lets us write each calculation
as a **SQL file** (a recipe that builds a new table). dbt runs the recipes in the right order,
**tests** the results (e.g. "no fund has two prices on the same day"), and **documents** how every table was made.

Tables are arranged as a **star schema**:
- **Fact tables** hold numbers over time: `fact_nav_daily` (price per fund per day),
  `fact_holding_monthly` (stocks held per fund per month).
- **Dimension tables** hold descriptions: `dim_scheme` (name, AMC, category, direct/regular),
  `dim_stock` (company, sector).
- `dim_scheme` is **SCD2** (Slowly Changing Dimension type 2): when a fund is renamed or changes
  category, the old version is kept with dates instead of overwritten, so history stays correct.

| Metric table | Calculates | For Priya |
|---|---|---|
| Regular-vs-direct cost gap | How much slower Regular grows than Direct for the same fund; the gap is the commission | "Your Regular plans grow about 1% a year slower" |
| Fund-pair overlap | % of two funds' money in the same stocks | "Your two funds share most of their top holdings" |
| Rolling returns, drawdown | Return over any 1/3/5-year window; worst fall from a peak | "Here's how bumpy each fund has been" |
| Concentration risk | Share of the portfolio in a few stocks or sectors | "About a third of your money is effectively in banks" |

### Stage 5: website and AI assistant (steps 6-8)

- **FastAPI is the kitchen.** It's the backend server: it receives the uploaded CAS, reads it, runs
  calculations against the warehouse and returns results. It's an **API**, so other programs can use it too.
- **Streamlit is the dining room.** It's the frontend: the pages the investor sees, with charts and an upload button.

The investor uploads their CAS PDF and sees their report: commission paid so far and projected,
fund overlap, concentration, and what Direct plans would have cost.

**The AI assistant** is a **LangGraph text-to-SQL agent**. For a question like *"How much commission
did I pay last year on Axis Bluechip?"*, it:
1. understands the question,
2. writes a SQL query,
3. runs it on the warehouse,
4. answers **with citations** to the table and period used.

It answers from real numbers, not memory.

Guardrails: **read-only** database login, **allowed tables only**, **row limits**, and **no buy/sell advice**.

Quality: **evals** (test questions with known answers) run automatically on every change and **block**
the change if answers get worse. **Langfuse tracing** records every step (question → SQL → result → answer)
so mistakes can be investigated.

## Why we use branches

**Analogy:** `main` is the official, clean copy of a book. You don't scribble on it. You make a
**photocopy** (a **branch**), write the new chapter there, and only after it's checked do you
merge it into the official copy. The request to merge is called a **pull request (PR)**.

Why bother:
- `main` always works; half-finished work never breaks it.
- Each change can be reviewed on its own ("this added the database", "this added the loader").
- It's how real teams work, and hiring managers look for it.

Our branches are **stacked**: each one starts from the previous one and adds one chapter:
```
main                          → only the README GitHub created ("# arth")
 └─ feat/scaffold             → + project skeleton: folders, settings, quality checks
     └─ feat/postgres         → + docker-compose.yml (the database)
         └─ feat/amfi-nav-loader → + real AMFI sample data, HANDOFF.md, this log
                                   (the loader code goes here next)
```
So the last branch contains everything, and `main` has nothing yet until the PRs are merged.

---

# Part 2: Task log

**Quick glossary**

| Word | Meaning |
|---|---|
| **Terminal** | A window where you type commands instead of clicking. |
| **Command** | One instruction typed into the terminal, e.g. `git status`. |
| **Repository (repo)** | A project folder whose full history git tracks. |
| **Commit** | A saved snapshot of the code, with a message saying what changed. |
| **Branch** | A separate line of work. You change things there without touching `main`. |
| **Push** | Upload your commits to GitHub. |
| **Container** | A sealed box running one program (here, the database), isolated from your system. |
| **Image** | The blueprint a container is made from (e.g. "Postgres 16"). |

---

## Task 0: Set up the computer

**Goal:** have the tools the project needs, at modern versions.

### What we found first
I ran version checks such as `python3 --version`, `docker --version` and `git --version`. Results:
Python was 3.10 (too old), and Docker, uv and gh were missing. Git was installed but had no
name/email. Port 5432 was already taken by an older Postgres 14 on your machine.

### Tools installed (you ran these, because they need your password or sudo)

| Tool | What it is | Command used |
|---|---|---|
| **uv** | Installs Python versions and libraries, and keeps a lockfile of exact versions. It's a fast replacement for pip + venv + pyenv. | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| **Docker** + **Docker Compose** | Docker runs containers. Compose starts several containers from one recipe file. | `sudo apt-get install -y docker.io docker-compose-v2` |
| **gh** | GitHub's official command-line tool, for logging in, pushing and opening PRs. | `sudo apt-get install -y gh` |

### Problems we hit and how they were fixed
1. **"permission denied" from Docker.**
   - *Why:* Docker only accepts users in the `docker` group. The command
     `sudo usermod -aG docker $USER` adds you, but Linux only reads groups at login.
   - *Fix:* log out and back in.
   - *Check:* `docker run --rm hello-world` printed "Hello from Docker!".
2. **The GitHub login browser didn't open.**
   - *Why:* `gh auth login` tries to open your browser, and the browser crashed (the `zygote` error lines).
   - *Fix:* I ran `gh auth login -h github.com --web` in the background, showed you the one-time code,
     and you entered it at `https://github.com/login/device`. That is the "device flow": you approve
     the login on a website, so no password is typed into the terminal.
3. **Git identity was literally "Your Name".**
   - *Fix:* `git config --global user.name "naidhruvakshat"` and `git config --global user.email ...`.
     This name/email is stamped on every commit.

### Two more settings
- `git config --global init.defaultBranch main` makes new repos start on a branch named `main`.
- `gh auth setup-git` tells git to borrow gh's login when pushing, so you're never asked for a password.

**Concepts:** dependency management, Unix groups/permissions, OAuth device flow.

---

## Task 1: Project skeleton (branch `feat/scaffold`)

**Goal:** a professional project layout with automatic quality checks, before writing any real code.

### Step 1: connect the empty folder to your GitHub repo
```bash
git init                                    # make this folder a git repository
git remote add origin https://github.com/naidhruvakshat/arth.git   # "origin" = nickname for GitHub
git fetch origin                            # download GitHub's history (it had 1 commit: README.md)
git checkout -b main --track origin/main    # create local main, linked to GitHub's main
git switch -c feat/scaffold                 # new branch for this feature
```

### Step 2: create folders
`mkdir -p src/arth ingestion dbt dags app infra tests docs`

| Folder | Will hold | Step |
|---|---|---|
| `src/arth/` | shared Python code (config, DB connection, logging) | 1+ |
| `ingestion/` | scripts that download public data into the database | 1-2 |
| `dbt/` | SQL models that reshape raw data into analysis tables | 3 |
| `dags/` | Airflow schedules (run loaders every day, backfill history) | 4 |
| `app/` | FastAPI backend + Streamlit website, CAS upload | 6 |
| `infra/` | Terraform: code that creates AWS cloud resources | 9 |
| `tests/` | automated tests | all |
| `docs/` | documentation (this file) | all |

Git can't store empty folders, so each folder got a short `README.md` or `__init__.py`.
`__init__.py` is a Python marker meaning "this folder is a package you can `import`".

### Step 3: config files (what's inside and why)

**`pyproject.toml`**: the project's ID card. It's the modern standard; one file replaces
`setup.py`, `requirements.txt` and several tool configs.
```toml
[project]
name = "arth"
requires-python = ">=3.12"          # refuse to run on older Python
dependencies = []                   # runtime libraries (added as we need them)

[dependency-groups]
dev = ["pre-commit", "pytest", "ruff"]   # tools for developers only, not for production

[tool.hatch.build.targets.wheel]
packages = ["src/arth", "ingestion"]     # which folders are importable Python packages

[tool.ruff.lint]
select = ["E", "W", "F", "I", "B", "UP", "S"]  # rule sets: style, bugs, imports, modern syntax, security

[tool.pytest.ini_options]
testpaths = ["tests"]               # where pytest looks for tests
markers = ["integration: needs a running Postgres"]  # label for tests that need the database
```

**`.gitignore`**: files git must never track. Key lines:
- `.env`: real passwords. `!.env.example` re-allows the template (`!` means "except").
- `.venv/`: installed libraries. Huge, and rebuildable with `uv sync`.
- `data/`: downloaded data files.
- `*.tfstate`, `*.tfvars`: Terraform files that can contain cloud secrets.

**`.env.example`**: a settings template with fake values. Code reads settings from the
environment instead of hard-coding them (the "12-factor app" config rule). You copy it to `.env`
and put real values there.

**`.pre-commit-config.yaml`**: checks that run automatically on every `git commit`:
| Hook | What it does |
|---|---|
| `trailing-whitespace`, `end-of-file-fixer` | tidy whitespace (skips `tests/fixtures/`, which must stay byte-exact) |
| `check-yaml`, `check-toml` | catch broken config files |
| `check-added-large-files` | block files over 500 KB (keeps data out of git) |
| `detect-private-key` | block commits containing private keys |
| `ruff-check` | lint: finds bugs and bad patterns, auto-fixes simple ones |
| `ruff-format` | formats code consistently |

**`.python-version`**: contains `3.12`, so uv always uses Python 3.12 in this folder.

**`tests/test_smoke.py`**: imports both packages and checks the version. A smoke test proves
the wiring works before there's real code to test.

### Step 4: install Python and tools
```bash
uv python install 3.12     # download a private Python 3.12 (system Python untouched)
uv python pin 3.12         # write .python-version
uv sync                    # create .venv/, install dev tools, write uv.lock
uv run pre-commit autoupdate   # bump hook versions to latest (v0.8.6 -> v0.17.6 for ruff)
uv run pre-commit install      # register the hook inside .git/hooks/ so it runs on commit
```
`uv.lock` records the exact version of every library and sub-library, so anyone running
`uv sync` gets an identical setup.

### Step 5: check, then commit
```bash
uv run ruff check .              # lint, result: "All checks passed!"
uv run ruff format --check .     # formatting, result: "10 files already formatted"
uv run pytest                    # tests, result: 1 passed
uv run pre-commit run --all-files    # all hooks on every file
git add -A && git commit -m "chore: scaffold project structure and dev tooling"
```
The first pre-commit run **fixed two files by itself** (a missing final newline in README.md,
a stray blank line in `tests/__init__.py`). It also flagged that the hook id `ruff` is an old alias,
so it was renamed to `ruff-check`.

**Commit-message style:** `chore:`, `feat:`, `test:`, `docs:` prefixes follow
"Conventional Commits", a widely used convention that makes history easy to scan.

**Concepts:** reproducible builds (lockfile), virtual environments, linting vs formatting,
shift-left quality checks, secrets out of version control.

---

## Task 2: Postgres database in Docker (branch `feat/postgres`)

**Goal:** a real Postgres 16 database on your laptop that's easy to start, stop and reset,
without installing Postgres directly onto your system.

**Tools:** Docker (runs the container), Docker Compose (reads the recipe file),
the official `postgres:16` image from Docker Hub, `psql` (Postgres command-line client, already on your machine).

```bash
git switch -c feat/postgres      # new branch on top of feat/scaffold
```

### The recipe: `docker-compose.yml`, line by line
```yaml
name: arth                          # project name; prefixes container/volume names

services:
  postgres:                         # one service called "postgres"
    image: postgres:16              # official Postgres, major version 16
    container_name: arth-postgres   # fixed, readable container name
    restart: unless-stopped         # auto-restart after a crash or reboot, unless you stopped it

    environment:                    # settings the Postgres image reads at first start
      POSTGRES_DB: ${POSTGRES_DB:-arth}       # database name; ${X:-arth} = "use X from .env, else 'arth'"
      POSTGRES_USER: ${POSTGRES_USER:-arth}   # login user
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}
                                    # ${X:?msg} = "if X is missing, REFUSE to start and print msg"

    ports:
      - "127.0.0.1:${POSTGRES_PORT:-5433}:5432"
      # format  host_ip:host_port:container_port
      # Inside the box Postgres listens on 5432. We expose it on your laptop as 5433,
      # because your system Postgres 14 already uses 5432.
      # 127.0.0.1 = only your laptop can connect, not other devices on your Wi-Fi.

    volumes:
      - pgdata:/var/lib/postgresql/data
      # Postgres stores its files in /var/lib/postgresql/data inside the box.
      # We map that to a Docker-managed "named volume" called pgdata.
      # Delete the container and the volume keeps the data.

    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U \"$${POSTGRES_USER}\" -d \"$${POSTGRES_DB}\""]
      # pg_isready asks Postgres "are you accepting connections?"
      # $$ escapes $ so Compose leaves it for the container's shell to fill in.
      interval: 5s                  # ask every 5 seconds
      timeout: 3s                   # each check may take up to 3 s
      retries: 10                   # 10 failures in a row = "unhealthy"
      start_period: 10s             # grace period while it boots

volumes:
  pgdata:                           # declare the named volume
```

### The private settings file: `.env`
```bash
cp .env.example .env                                   # copy the template
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/" .env
#  sed -i  = edit the file in place
#  s/A/B/  = replace line A with B
#  openssl rand -hex 16 = generate a random 32-character password
chmod 600 .env                                         # only your user can read it
git check-ignore -v .env                               # confirm git ignores it -> ".gitignore:2:.env"
docker compose config --quiet                          # validate the YAML, result: valid
```
Compose automatically reads `.env` from the same folder and fills in the `${...}` values.

### Start it
```bash
docker compose up -d --wait
#  up      = create and start the containers in the recipe
#  -d      = "detached": run in the background, give the terminal back
#  --wait  = don't return until the healthcheck says healthy
docker compose ps        # result: arth-postgres  Up (healthy)  127.0.0.1:5433->5432/tcp
```
The first run downloaded the `postgres:16` image (about 150 MB). Later starts are instant.

**Security fix during this task:** the first version had `"5433:5432"` without `127.0.0.1`.
`docker compose ps` showed `0.0.0.0:5433`, meaning open to the whole network. I added
`127.0.0.1:` and restarted.

### How it was checked
```bash
set -a; . ./.env; set +a          # load .env values into this terminal session
export PGPASSWORD="$POSTGRES_PASSWORD"   # psql reads the password from this variable
psql -h localhost -p 5433 -U arth -d arth -c "show server_version;"   # result: 16.16
psql ... -c "create table persist_check(note text); insert into persist_check values ('survived');"
docker compose down               # DELETE the container (and its network)
docker compose up -d --wait       # create a brand-new container
psql ... -c "select note from persist_check;"   # result: survived (the volume kept the data)
psql ... -c "drop table persist_check;"         # clean up
git add -A && git commit -m "feat: add local Postgres 16 via docker compose"
```

### Commands for daily use
| Command | Does |
|---|---|
| `docker compose up -d --wait` | start the database |
| `docker compose ps` | is it running and healthy? |
| `docker compose logs postgres` | read the database's own log |
| `docker compose down` | stop and remove the container (data kept) |
| `docker compose down -v` | also delete the volume, **wiping all data** |

**Concepts:** containers vs images, port mapping, named volumes (storage separate from compute),
health/readiness checks, fail-fast configuration, least network exposure.

---

## Task 3: Inspect the real AMFI file and save test data (branch `feat/amfi-nav-loader`)

**Goal:** learn the file's *real* format before writing a parser, and keep real examples to test against.

**Tools:** `curl` (downloads URLs), and standard Linux text tools: `head` (first lines),
`wc -l` (count lines), `cat -A` (show hidden characters), `awk` (split lines into fields
and count/filter), `cut` (pick a column), `sort | uniq -c` (count distinct values), `grep` (search), `sed -n` (print chosen lines).

### Download (into a scratch folder, not the repo)
```bash
curl -sSL -m 60 -o NAVAll.txt https://www.amfiindia.com/spages/NAVAll.txt
#  -L  follow redirects (it redirected to portal.amfiindia.com)
#  -m 60  give up after 60 seconds
#  -o  save to this file
file NAVAll.txt    # result: UTF-8 text, with CRLF line terminators
wc -l NAVAll.txt   # result: 18329 lines
```

### Inspection commands and what they revealed
| Command (simplified) | Question | Answer |
|---|---|---|
| `head -20 NAVAll.txt \| cat -A` | What do lines look like? | Header row, then category/AMC title lines, then `;`-separated data. `^M` at line ends means Windows CRLF endings. |
| `awk -F';' '{print NF}' \| sort \| uniq -c` | How many fields per line? | 14,493 lines have **8 fields** (data). 3,835 have 1 (titles or blanks). |
| `cut -d';' -f5 \| sort \| uniq -c` | What Plan values exist? | "Regular Plan", "Direct Plan", or **blank** (~5.7k). |
| `cut -d';' -f8 \| sort \| uniq -c` | Is everything today's date? | No. **839 distinct dates**, back to 2015 (closed funds). |
| `grep -Ev '^[0-9.]+$'` on NAV column | Any non-numbers? | None, but `0.0000` exists. |
| same on ISIN columns | Any non-ISINs? | `-`, `Redeemed`, `HDFCNIVODG`, one with a trailing space. |
| `uniq -d` on scheme code | Duplicate codes? | None, so the scheme code is a reliable key. |
| context check before data blocks | Are titles always followed by an AMC line? | Not always. 3 categories start directly with data, and the AMC carries over. |

### Save the sample
```bash
sed -n '1,14p; 219,220p; 263,272p; ...' NAVAll.txt > tests/fixtures/amfi_nav_sample.txt
```
`sed -n 'A,Bp'` prints lines A to B **exactly as they are**, so the 58 chosen lines keep the
original bytes (CRLF, curly apostrophe). Each line range was picked to include one of the
surprises above. `tests/fixtures/README.md` records where they came from.

```bash
git switch -c feat/amfi-nav-loader
git add tests/fixtures && git commit -m "test: add real AMFI NAV sample fixture covering format edge cases"
```

**Concepts:** data profiling, "inspect before you parse", test fixtures from real data, edge cases.

---

## Task 4: Session wrap-up

```bash
git add HANDOFF.md && git commit -m "docs: add HANDOFF.md for session 1 ..."
git push -u origin feat/scaffold          # upload; -u links local branch to the GitHub branch
git push -u origin feat/postgres
git push -u origin feat/amfi-nav-loader
git ls-remote --heads origin               # list branches on GitHub to confirm
git ls-tree -r --name-only origin/feat/amfi-nav-loader | grep -x .env   # .env NOT on GitHub (confirmed)
```

**Branch layout:** each branch builds on the one before it ("stacked branches"):
```
main ── feat/scaffold ── feat/postgres ── feat/amfi-nav-loader
```

---

## Task 5: This build log
Created `docs/BUILD_LOG.md` (this file), at your request, so the work isn't hidden.
It gets a new section after every task from now on.

---

## Task 6: Big-picture section
Added **Part 1: The big picture** to the top of this file: what Arth is (with the Priya example),
the five-stage assembly line as a diagram, what each stage does, and why we use branches.
The diagram is written in **Mermaid**, a text format that GitHub draws as a picture automatically.

---

## Task 7: The AMFI loader (branch `feat/amfi-nav-loader`)

**Goal:** a program that downloads today's AMFI price file, reads it correctly, and saves it into
Postgres, so that running it twice never creates duplicates.

**Tools:** Python 3.12, `httpx` (download), `psycopg` (talk to Postgres), `python-dotenv` (read `.env`),
pytest (tests), ruff (style).

### Libraries added
```bash
uv add httpx "psycopg[binary]"    # edits pyproject.toml and uv.lock
uv add python-dotenv
```
`psycopg[binary]` installs a pre-built version so nothing has to be compiled.

### Files created
| File | Purpose |
|---|---|
| `src/arth/db.py` | `get_connection()`: reads `POSTGRES_*` settings from the environment or `.env` and opens a connection. A missing password gives a clear error. |
| `ingestion/amfi_nav.py` | download, parse, quality gate, load, run log, `main()` |
| `tests/test_amfi_nav_parser.py` | 17 tests of the parser on the real sample (no database needed) |
| `tests/test_amfi_nav_load.py` | 8 integration tests that load into the real Postgres |

### How `ingestion/amfi_nav.py` works
1. **`download_nav_file()`**: GET the URL, follow the redirect, retry connection errors 3 times, 60 s timeout.
2. **`parse_nav_file()`**: reads line by line and keeps **state**. A line containing `;` is a price row; a
   line like `Open Ended Schemes(...)` sets the current category; any other lone text line sets the current
   fund house (AMC). Each price row gets the current AMC and category stamped on it.
   - NAV becomes `Decimal` (exact, never float). Dates are read with a hand-written month table because
     Python's `%b` depends on the computer's language settings.
   - ISINs that are not `IN` + 10 letters/digits (`-`, `Redeemed`, `HDFCNIVODG`) become NULL.
   - Bad lines are counted and skipped, not raised.
3. **`check_quality()`** (data quality gate): stops the run if nothing parsed or if more than 1% of data lines are bad.
4. **`load_rows()`**, all inside **one transaction**:
   - `CREATE TEMP TABLE stg_amfi_nav` (temporary holding table),
   - `COPY ... FROM STDIN` bulk-loads all rows into it (much faster than one INSERT per row),
   - `INSERT ... ON CONFLICT (scheme_code, nav_date) DO UPDATE ... WHERE <something changed>` merges it into
     `raw.amfi_nav`. This is the **upsert**. The `WHERE ... IS DISTINCT FROM` part means unchanged rows are
     left completely alone.
   - `RETURNING (xmax = 0)` tells us, per row, whether it was inserted (true) or updated (false), which is how
     we count inserted / updated / unchanged.
5. **`run()`**: writes a `running` row to `raw.load_runs` first, does the work, then marks it `success` or
   `failed` (with the error text). The log write is outside the load transaction, so a failed load still
   leaves a record.
6. **`main()`**: sets up logging and returns exit code 0 or 1, which schedulers like Airflow use to know if it worked.

### Tables created (`raw` schema)
- `raw.amfi_nav`: primary key `(scheme_code, nav_date)`; columns for ISINs, name, plan, option, `nav numeric`,
  amc, scheme_type, category, `loaded_at`, `updated_at`.
- `raw.load_runs`: one row per run (started/finished, status, counts, error).

### Commands run
```bash
uv run ruff format .            # auto-format
uv run ruff check .             # lint
uv run pytest -q                # all tests: 26 passed
uv run python -m ingestion.amfi_nav     # the real run (twice)
```
`-m ingestion.amfi_nav` means "run this module as a program".

### Results (live file, 2026-12-10)
| | read | inserted | updated | unchanged |
|---|---|---|---|---|
| Run 1 | 14,502 | 14,502 | 0 | 0 |
| Run 2 (same data) | 14,502 | 0 | 0 | 14,502 |

Table still has 14,502 rows after both runs. Exit code 0 both times.

### How the integration tests stay safe
Each test runs inside `connection.transaction(force_rollback=True)`: everything is undone when the test
ends, so tests never leave rows behind and never touch the real data. If Postgres isn't running, they are skipped.

### Problem found by the tests, and the fix
The temp table was set to `ON COMMIT DROP`. Inside a test (a bigger transaction that never commits) it stayed
alive, so a second load failed with "relation already exists". The loader now runs `DROP TABLE IF EXISTS`
before creating it and `DROP TABLE` when done, so it works inside any transaction.

### Not tested yet
`download_nav_file()` was verified only against the live site, not in an automated test.

**Concepts:** idempotency / upsert, transactions (all or nothing), staging table, bulk `COPY`, state-machine
parser, data quality gate, run log (auditability), exit codes, integration tests with rollback.
