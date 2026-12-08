# Build Log: what we built, how, and with what

A plain-language record of every task. For each task it shows the **tools** used,
the **exact commands** that were run, the **files** created (with what each line is for),
how it was **checked**, and the **concepts** behind it.
Updated after every task. Newest task at the bottom.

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
