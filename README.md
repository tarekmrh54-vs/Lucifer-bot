# Lucifer Messenger Bot

Lucifer is a Python Messenger bot built on `fbchat-v2`. The old Djamel-Fca project is used as an architectural reference only; its JavaScript runtime is not copied. Lucifer remains Python and keeps the new `fbchat-v2` transport and E2EE bridge.

## Included interfaces

- **Web Control Center** (`/`): Responsive Windows 7 Aero / Water Glass dashboard with Messenger transport status, live console, command registry with live enable/disable controls, administrator management, editable bot name/prefix, and local light/dark themes and wallpapers.
- **Messenger CP** (`.cp`): reply-driven control panel inside Messenger. It supports the current private conversation, selecting other private chats, and group management. For a one-to-one DM, the thread is classified as private even though the thread metadata may contain two members.

The dashboard supports limited live administration: commands can be enabled or disabled without restarting, while bot name and prefix changes require a restart. The Account session page accepts a validated appstate JSON export or Cookie header, stores it in the configured private session file, refreshes its backup, and never displays or logs cookie values. It does not accept Facebook email or password credentials and does not include a remote source-code editor.

## Requirements

- Python 3.11+ (Docker image uses Python 3.13)
- Docker for Railway / Render / Oracle Cloud deployments
- A valid session supplied at runtime; no session is included in this archive
- `DASHBOARD_PASSWORD` with at least 12 characters

## Local setup

1. Create a virtual environment and install `requirements.txt` (the local install uses the upstream Python package; Docker is the recommended way to keep its E2EE bridge revision aligned).
2. Copy `LUCIFER-SETTINGS.example.json` to `LUCIFER-SETTINGS.json`.
3. Put your session file outside version control, e.g. `./private/appstate.json`, then set `APPSTATE_FILE=./private/appstate.json`.
4. Copy `.env.example` to `.env`, set a long unique `DASHBOARD_PASSWORD`, set `OWNER_ID`, and configure `ENABLE_E2EE=1` / `E2EE_FALLBACK=0`.
5. Run `python Lucifer.py`.
6. Open `http://localhost:5000` and sign in. The dashboard refuses login until `DASHBOARD_PASSWORD` is changed from the example placeholder to a unique password of at least 12 characters.

Never commit `.env`, `appstate.json`, its backups, or `LUCIFER-SETTINGS.json` if it contains account identifiers. Rotate any session that has previously been shared in an archive or repository.

## Roles

- **Owner:** `OWNER_ID` environment variable, or `ownerGuard.ownerId` in the settings file.
- **Super administrator:** IDs in `superAdmins`.
- **Administrator:** IDs in `admins`.
- Admin-only commands are **fail-closed**: an empty admin list does not grant access to everyone.

The Messenger `adminadd` command adds an administrator. The dashboard can add/remove administrators and super administrators. Configure the owner separately; the dashboard will not remove the owner.

## Private chats (DM)

- Send `.cp` in a private chat to manage that conversation.
- Send `.cp` in a group and choose the private-chat section to browse direct-message threads.
- The panel replies in the conversation where it was opened; actions are applied to the selected target DM.
- E2EE events retain their original event flag and are not routed through the legacy JavaScript transport.

If the upstream library omits explicit thread-type metadata, the DM/group list uses a conservative member-count fallback (`>2` members means group). A two-person group may therefore need library metadata to be classified perfectly; the active conversation itself uses the event's thread type.

## E2EE and library compatibility

The E2EE bridge and Python package are installed from the **same source checkout during Docker build**. The entrypoint does not update `fbchat-v2` after the bridge is built. This avoids silently pairing a newly updated Python library with an older bridge binary.

E2EE is not silently downgraded by default. Set `E2EE_FALLBACK=1` only if you explicitly accept regular Messenger mode when E2EE startup fails. For an E2EE-only deployment, set `mqtt=false` and `e2ee=true` in the settings file, and keep `E2EE_FALLBACK=0`.

## Deployments

### Railway

- Deploy from the Dockerfile.
- Configure `/health` as the service health-check path.
- Add `DASHBOARD_PASSWORD`, `APPSTATE_FILE`, `OWNER_ID`, `ENABLE_E2EE=1`, `E2EE_FALLBACK=0`, and `RESTART_ON_SESSION_UPLOAD=1` as variables.
- Attach a persistent volume at `/data`; set `APPSTATE_FILE=/data/appstate.json`, `CONFIG_FILE=/data/LUCIFER-SETTINGS.json`, `DATA_DIR=/data/data`, and `STATE_DIR=/data/.state`. Place the session at the configured path.
- Keep a single replica when using local file-backed session and configuration state; multiple replicas do not share command-toggle state unless the files are on shared storage.
- After any valid session upload, Lucifer stops so the new session can be loaded. With `RESTART_ON_SESSION_UPLOAD=1`, it exits as a failure and Railway's restart policy starts it automatically; otherwise start it manually.
- Keep `UPDATE_ON_START=0` (the entrypoint no longer updates the library independently).

### Render

- Use the included `render.yaml` as a starting point.
- Create the service as a Docker **Web Service** so the dashboard and `/health` endpoint are reachable.
- Set `DASHBOARD_PASSWORD` and upload the session to the mounted persistent disk at `/var/data/appstate.json`. The blueprint persists settings and runtime state there too.
- The Account session page can replace that appstate file; `RESTART_ON_SESSION_UPLOAD=1` asks the host to restart the service after a validated upload.
- The upload restart relies on the host restarting failed processes; if disabled, the bot stops after replacing the session and must be restarted from the host panel.
- Keep E2EE variables set as shown in the blueprint; verify the bridge starts in Render logs.
- Keep a single instance with file-backed session/configuration state unless shared storage is configured.

### Oracle Cloud / VPS / local Docker

- Copy `.env.example` to `.env` and set secrets.
- Create `./private/` and place the session at `./private/appstate.json`. Docker Compose mounts the whole folder read-write at `/data`, where Lucifer also persists settings and runtime state. The appstate backup is created beside the session file.
- Run `docker compose up -d --build`.
- Restrict dashboard access with a firewall or reverse proxy with HTTPS. Do not expose the dashboard directly over plain HTTP on a public network.

All providers use the same container and `PORT` environment variable. Persistent storage is provider-specific and must be configured by the operator. Docker Compose keeps appstate, settings, engine state, caches and session-hold state under `./private/`; Render/Railway require equivalent persistent-volume paths. The container health check uses `/health`.

## Protection model

Lucifer keeps reliability and account-security controls: single-instance lock, session validation and file permissions, session-hold on authentication/checkpoint failures, flood/rate limits, bounded retries, crash fingerprints, quiet-hours controls and resource/event-loop watchdog checks.

**Human-like randomized command delays are disabled by default. It does not port platform-evasion or stealth behavior** such as rotating browser fingerprints/user agents, fabricated presence, automated profile visits, or fake read/typing activity intended to disguise automation. These mechanisms are unreliable and can put the account at risk. Typing indicators in CP are a normal user-facing feature and are not used as an evasion layer.

## Important limitations

- `fbchat-v2` uses some internal Python modules for features not exposed publicly. Those APIs can change upstream; test the exact Docker image after any dependency update.
- Dashboard status reflects the library's exposed connection metrics, not a guarantee that Facebook services are healthy.
- E2EE must be tested on the actual host and account. A successful unit-test run cannot validate Facebook login, bridge compatibility, or private/group message delivery.
- This package does not contain an appstate/session file. Supply your own secure session at runtime.


## إضافات الأوامر والصلاحيات

- `song`: أمر الموسيقى الموجود في المشروع الأساسي.
- `pin` / `pinterest`: بحث صورة وإرسال نتيجة واحدة؛ يمكن تغيير مزود البحث عبر `PINTEREST_API_URL`.
- `imagegen`: توليد صورة؛ يمكن ضبط `IMAGEGEN_API_URL` أو استخدام المزود الافتراضي.
- `ai`: دردشة مع واجهة متوافقة مع OpenAI عبر `OPENAI_API_KEY` و`OPENAI_BASE_URL` و`OPENAI_MODEL`.
- `translate`: ترجمة نص قصير.
- `weather`: الطقس الحالي عبر Open-Meteo.
- `greet`: رسالة ترحيب.
- `lucifer`: رسائل تلقائية بفاصل زمني؛ تتوقف بعد 3 رسائل متتالية وتستأنف عند أول رسالة بشرية. إذا مرّت 16 دقيقة من الصمت، يرسل 😂 ويغادر المجموعة. أمثلة: `.lucifer أهلاً 60 120`، `.lucifer status`، `.lucifer off`؛ ويتطلب صلاحية Admin.

### مستويات الإدارة

- المستوى 0: مستخدم عادي.
- المستوى 1: مساعد (يمكن ضبطه في `adminLevels`).
- المستوى 2: Admin.
- المستوى 3: SuperAdmin / Owner.

الأوامر الحساسة تظل محمية حتى عندما تكون الأوامر العامة مفتوحة. أمر `adminadd` يتطلب المستوى 3. أمر `lock on/off/status` يتحكم في إتاحة الأوامر العامة ويحفظ الحالة في `LUCIFER-SETTINGS.json`.

### متغيرات البيئة الإضافية

- `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`
- `IMAGEGEN_API_URL`
- `PINTEREST_API_URL`

لا يغيّر Lucifer هوية الجهاز عشوائياً ولا يصطنع نشاطاً بشرياً لتجاوز أنظمة المنصة. يعتمد على مراقبة الاتصال، منع التكرار، وحدود الإرسال وإعادة المحاولة الآمنة.
