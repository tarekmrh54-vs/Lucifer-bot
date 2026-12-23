# Lucifer deployment checklist

## Before first start

- Copy `.env.example` to `.env` and replace `DASHBOARD_PASSWORD` with a unique password of at least 12 characters.
- Set `OWNER_ID` to the account ID that owns this bot.
- Put your own valid session at `./private/appstate.json`. Never add it to Git or send it in a public archive.
- Keep `ENABLE_E2EE=1` and `E2EE_FALLBACK=0` unless you intentionally choose a different security mode.
- Review `LUCIFER-SETTINGS.example.json`, copy it to `LUCIFER-SETTINGS.json` for a local non-container run, and configure the owner/admin IDs.

## Docker Compose storage

Compose mounts `./private` at `/data` and configures:

- `/data/appstate.json`: Messenger session and permission-restricted backup.
- `/data/LUCIFER-SETTINGS.json`: live bot settings, including lock/admin changes made at runtime.
- `/data/data/`: engine state, add-lock state, CP state, crash fingerprints and song cache.
- `/data/.state/`: instance lock and session-hold state.

Do not mount `/data` read-only. The bot needs to create/update its backup and state files.

## Start and verify

```bash
mkdir -p private
# Place appstate.json inside private/ before starting.
cp .env.example .env
# Edit .env and set a real dashboard password and OWNER_ID.
docker compose up -d --build
docker compose ps
docker compose logs -f lucifer
```

Open `http://localhost:5000` locally. For a public deployment, put the dashboard behind HTTPS and restrict access; do not expose the dashboard directly over plain HTTP.

The container health check calls `/health` on the configured `PORT`. A healthy dashboard endpoint does not prove that Messenger login or E2EE works; verify the bot's startup logs and test messaging with a controlled account.

## Persistent cloud deployment

Attach a persistent disk and point all state paths to it. For the included Render blueprint these are under `/var/data`. For Railway, configure equivalent environment variables and mount a persistent volume at `/data`.

## Validation performed for this package

- Python source compilation.
- 234 LUCIFER-ENGINE unit tests.
- Dashboard JavaScript syntax check.
- JSON and YAML parsing.
- Entrypoint Bash syntax check.

A Docker daemon was not available in the editing environment, so an actual image build, container start, Messenger login and live E2EE round-trip were not executed here.
