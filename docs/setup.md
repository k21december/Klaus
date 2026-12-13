# Setup

## Prerequisites

- Docker with the compose v2 plugin (`docker compose version` must work). Compose's build step also needs buildx 0.17 or later. On a Debian box with only `docker.io`, install both plugins from their GitHub releases into `/usr/local/lib/docker/cli-plugins/` (that's what was done on the dev machine), or use Docker's own apt repo.
- For running without Docker: Python 3.12 and Node 22.
- Optional: `OPENAI_API_KEY` for the OpenAI planner. Without it Klaus uses the offline demo planner.

## Run with Docker

```bash
cp .env.example .env
# edit .env: set KLAUS_OWNER_PASSWORD (12+ chars, not the sample)
docker compose up --build
```

Open http://127.0.0.1:8000 (or `KLAUS_HTTP_PORT` if you set it) and sign in with `KLAUS_OWNER_EMAIL` and that password.

Run a goal from the command line inside the container (the CLI stands in for the Discord bot):

```bash
docker compose exec klaus klaus run "What is 17 * 23?"          # prints 17 * 23 = 391
docker compose exec klaus klaus run --owner "brief my inbox"    # owner policy: all tools
```

Check the whole thing in one go (builds, waits for healthy, checks `/api/health`, runs the sample task, tears down):

```bash
bash scripts/check_compose.sh
```

If the Docker daemon isn't running: `sudo dockerd >/tmp/dockerd.log 2>&1 &`. The check scripts fall back to `sudo -n docker` when your user can't reach the socket.

## Run without Docker

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .     # installs the `klaus` command
.venv/bin/klaus run "What is 17 * 23?"
bash scripts/start_local.sh              # web console
```

## Evals

```bash
klaus eval                                          # mock suite, offline, free
klaus eval --planner openai --suite all --repeat 2  # needs OPENAI_API_KEY; capped by KLAUS_EVAL_BUDGET_USD (default 2)
make check                                          # everything CI runs, including the eval gate
```

The live suite's web tasks need a Playwright browser: `.venv/bin/playwright install chromium`.
