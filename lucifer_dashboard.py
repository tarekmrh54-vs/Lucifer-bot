"""Lucifer Web Control Center with authenticated APIs and limited live controls.

Session values are accepted only for replacement, then kept out of responses
and logs; private messages and raw exception payloads remain private.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
ENGINE_DIR = ROOT / "LUCIFER-ENGINE"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))
from lucifer_engine.security import (  # noqa: E402
    MAX_APPSTATE_BYTES,
    parse_appstate_payload,
    write_appstate,
)

CONFIG_PATH = Path(os.environ.get("CONFIG_FILE", str(ROOT / "LUCIFER-SETTINGS.json")))
LOGS: deque[dict[str, Any]] = deque(maxlen=500)
_LOG_LOCK = threading.Lock()
_TOKENS: dict[str, float] = {}
_TOKEN_LOCK = threading.Lock()
_SERVER: ThreadingHTTPServer | None = None
_BOT: Any = None
_CONFIG: dict[str, Any] = {}
_STARTED_AT = time.time()
_CONFIG_LOCK = threading.RLock()
_SESSION_LOCK = threading.Lock()
_SESSION_RESTART_CALLBACK: Callable[[], bool] | None = None


def _minimum_dashboard_password_length() -> int:
    local_demo = os.environ.get("LUCIFER_DEMO", "").lower() in {"1", "true", "yes"}
    local_host = os.environ.get("DASHBOARD_HOST", "0.0.0.0").lower() in {
        "127.0.0.1",
        "localhost",
        "::1",
    }
    return 11 if local_demo and local_host else 12


def add_log(line: str, level: str = "INFO") -> None:
    clean = str(line).replace("\x1b", "")[-2000:]
    with _LOG_LOCK:
        LOGS.append({"ts": time.time(), "level": level, "line": clean})


def _read_config() -> dict[str, Any]:
    try:
        value = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return dict(_CONFIG)


def _write_config(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = CONFIG_PATH.with_suffix(CONFIG_PATH.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, CONFIG_PATH)


def _snapshot() -> dict[str, Any]:
    bot = _BOT
    result: dict[str, Any] = {
        "name": str(_CONFIG.get("botName") or "Lucifer"),
        "mode": "demo" if bot is None else "live",
        "status": "starting", "uptime": round(time.time() - _STARTED_AT),
        "memory_mb": 0, "commands": 0, "connection": "unknown",
        "e2ee": "configured", "prefix": str(_CONFIG.get("prefix", ".")),
    }
    result["e2ee"] = (
        "enabled"
        if bool(_CONFIG.get("e2ee", False))
        and os.environ.get("ENABLE_E2EE", "1") != "0"
        else "disabled"
    )
    result["prefix"] = str(_CONFIG.get("prefix", "."))
    if bot is None:
        result["connection"] = "not connected"
        result["status"] = "demo"
        return result
    try:
        snap = bot.metrics.snapshot()
        result["connection"] = str(getattr(snap, "connection_state", "unknown"))
        result["status"] = "online" if result["connection"] == "connected" else "degraded"
    except Exception:
        pass
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["memory_mb"] = round(rss / (1024 if os.name != "darwin" else 1024 * 1024), 1)
    except Exception:
        pass
    try:
        result["commands"] = len(getattr(getattr(bot, "_lucifer_registrar", None), "registry", {}))
    except Exception:
        pass
    return result


def _safe_config() -> dict[str, Any]:
    cfg = _read_config()
    disabled_commands = cfg.get("disabledCommands", [])
    if not isinstance(disabled_commands, list):
        disabled_commands = []
    return {
        "botName": str(cfg.get("botName") or "Lucifer"),
        "version": cfg.get("version", "1.0.0"),
        "prefix": str(cfg.get("prefix") or "."),
        "e2ee": bool(cfg.get("e2ee", False)),
        "mqtt": bool(cfg.get("mqtt", True)),
        "admins": [str(x) for x in cfg.get("admins", []) if str(x).strip()],
        "superAdmins": [str(x) for x in cfg.get("superAdmins", []) if str(x).strip()],
        "disabledCommands": [
            str(x).strip().lower()
            for x in disabled_commands
            if isinstance(x, str) and x.strip()
        ],
        "adminLevels": {str(k): int(v) for k, v in ((cfg.get("adminLevels") if isinstance(cfg.get("adminLevels"), dict) else {})).items()
                        if str(v).isdigit() and 1 <= int(v) <= 3},
        "adminOnly": bool((cfg.get("adminOnly") or {}).get("enable", False)),
        "ownerConfigured": bool(str((cfg.get("ownerGuard") or {}).get("ownerId") or os.environ.get("OWNER_ID", "")).strip()),
        "dashboard": {"enabled": True},
    }


def _validate_bot_config(body: dict[str, Any]) -> tuple[str, str]:
    name = body.get("botName")
    prefix = body.get("prefix")
    if not isinstance(name, str):
        raise ValueError("Bot name must be text")
    name = name.strip()
    if not name or len(name) > 48 or any(ord(char) < 32 for char in name):
        raise ValueError("Bot name must contain 1–48 printable characters")
    if not isinstance(prefix, str):
        raise ValueError("Prefix must be text")
    prefix = prefix.strip()
    if not prefix or len(prefix) > 4 or any(char.isspace() or ord(char) < 32 for char in prefix):
        raise ValueError("Prefix must contain 1–4 non-space characters")
    return name, prefix


def _issue_token() -> str:
    token = secrets.token_urlsafe(32)
    with _TOKEN_LOCK:
        now = time.time()
        for key, expiry in list(_TOKENS.items()):
            if expiry <= now:
                _TOKENS.pop(key, None)
        _TOKENS[token] = now + 8 * 3600
    return token


def _valid_token(token: str) -> bool:
    with _TOKEN_LOCK:
        expiry = _TOKENS.get(token)
        if not expiry or expiry <= time.time():
            _TOKENS.pop(token, None)
            return False
        return True


def _appstate_path() -> Path:
    return Path(os.environ.get("APPSTATE_FILE") or "appstate.json")


def _session_restart_enabled() -> bool:
    enabled = os.environ.get("RESTART_ON_SESSION_UPLOAD", "0").strip().lower()
    return bool(_SESSION_RESTART_CALLBACK) and enabled in {"1", "true", "yes", "on"}


def _session_status() -> dict[str, Any]:
    path = _appstate_path()
    if path.is_file():
        try:
            cookies = parse_appstate_payload(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {
                "configured": True,
                "valid": False,
                "source": "appstate file",
                "cookieCount": 0,
                "persistentPathConfigured": bool(os.environ.get("APPSTATE_FILE")),
                "restartOnUploadEnabled": _session_restart_enabled(),
            }
        return {
            "configured": True,
            "valid": True,
            "source": "appstate file",
            "cookieCount": len(cookies),
            "persistentPathConfigured": bool(os.environ.get("APPSTATE_FILE")),
            "restartOnUploadEnabled": _session_restart_enabled(),
        }
    environment_configured = bool(
        os.environ.get("FB_SESSION_KEY") or os.environ.get("FB_COOKIES")
    )
    return {
        "configured": environment_configured,
        "valid": None,
        "source": "environment" if environment_configured else "none",
        "cookieCount": 0,
        "persistentPathConfigured": bool(os.environ.get("APPSTATE_FILE")),
        "restartOnUploadEnabled": _session_restart_enabled(),
    }


class RequestBodyTooLarge(ValueError):
    pass


class Handler(BaseHTTPRequestHandler):
    server_version = "LuciferDashboard/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        add_log("[dashboard] " + (fmt % args), "DEBUG")

    def _json(self, status: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(raw)

    def _body(self, max_bytes: int = 16_384) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length < 0 or length > max_bytes:
            raise RequestBodyTooLarge
        raw = self.rfile.read(length) if length else b"{}"
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return value

    def _authorized(self) -> bool:
        token = self.headers.get("X-Lucifer-Token", "")
        return bool(token and _valid_token(token))

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            return self._json(200, {"ok": True, "service": "lucifer-dashboard"})
        if path == "/":
            asset = ROOT / "dashboard" / "index.html"
            try:
                raw = asset.read_bytes()
            except OSError:
                return self._json(503, {"ok": False, "error": "dashboard assets missing"})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers(); self.wfile.write(raw); return
        if path.startswith("/assets/"):
            rel = path.removeprefix("/assets/")
            asset = (ROOT / "dashboard" / "assets" / rel).resolve()
            base = (ROOT / "dashboard" / "assets").resolve()
            if base not in asset.parents or not asset.is_file():
                return self._json(404, {"ok": False})
            raw = asset.read_bytes(); mime = "text/css; charset=utf-8" if asset.suffix == ".css" else "application/javascript; charset=utf-8"
            self.send_response(200); self.send_header("Content-Type", mime); self.send_header("Content-Length", str(len(raw))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(raw); return
        if path == "/api/auth-check":
            return self._json(200 if self._authorized() else 401, {"ok": self._authorized()})
        if not self._authorized():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        if path == "/api/stats":
            return self._json(200, {"ok": True, "stats": _snapshot(), "config": _safe_config()})
        if path == "/api/logs":
            with _LOG_LOCK: logs = list(LOGS)[-200:]
            return self._json(200, {"ok": True, "logs": logs})
        if path == "/api/session/status":
            return self._json(200, {"ok": True, "session": _session_status()})
        if path == "/api/commands":
            reg = getattr(_BOT, "_lucifer_registrar", None)
            registry = getattr(reg, "registry", {})
            disabled = set(getattr(reg, "disabled_commands", set()))
            commands = [
                {**command, "enabled": str(name).lower() not in disabled}
                for name, command in registry.items()
            ]
            return self._json(200, {"ok": True, "commands": commands})
        if path == "/api/admins":
            return self._json(200, {"ok": True, "config": _safe_config()})
        return self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/session":
            if not self._authorized():
                return self._json(401, {"ok": False, "error": "unauthorized"})
            try:
                body = self._body(MAX_APPSTATE_BYTES + 4096)
            except RequestBodyTooLarge:
                return self._json(413, {"ok": False, "error": "Cookie data exceeds the size limit"})
            except Exception:
                return self._json(400, {"ok": False, "error": "invalid request"})
            supplied_password = body.get("dashboardPassword")
            expected_password = os.environ.get("DASHBOARD_PASSWORD", "")
            if not isinstance(supplied_password, str) or not hmac.compare_digest(
                supplied_password.encode(), expected_password.encode()
            ):
                return self._json(401, {"ok": False, "error": "Password confirmation failed"})
            try:
                cookies = parse_appstate_payload(body.get("appstate"))
            except ValueError as error:
                return self._json(400, {"ok": False, "error": str(error)})
            with _SESSION_LOCK:
                appstate_path = _appstate_path()
                try:
                    write_appstate(appstate_path, cookies)
                except OSError as error:
                    add_log(f"[dashboard] session save failed: {type(error).__name__}", "ERROR")
                    return self._json(500, {"ok": False, "error": "Could not save the session"})
                backup_updated = True
                try:
                    write_appstate(
                        appstate_path.with_suffix(appstate_path.suffix + ".bak"),
                        cookies,
                    )
                except OSError as error:
                    backup_updated = False
                    add_log(
                        f"[dashboard] session backup refresh failed: {type(error).__name__}",
                        "ERROR",
                    )
            restart_scheduled = False
            if _SESSION_RESTART_CALLBACK is not None:
                try:
                    restart_scheduled = bool(_SESSION_RESTART_CALLBACK())
                except Exception as error:
                    add_log(
                        f"[dashboard] session restart request failed: {type(error).__name__}",
                        "ERROR",
                    )
            add_log(f"Messenger session replaced ({len(cookies)} cookies)", "WARN")
            return self._json(
                200,
                {
                    "ok": True,
                    "cookieCount": len(cookies),
                    "backupUpdated": backup_updated,
                    "restartScheduled": restart_scheduled,
                    "restartRequired": not restart_scheduled,
                },
            )
        try:
            body = self._body()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid JSON"})
        if path == "/api/login":
            expected = os.environ.get("DASHBOARD_PASSWORD", "")
            supplied = str(body.get("password", ""))
            minimum = _minimum_dashboard_password_length()
            if len(expected) < minimum:
                return self._json(503, {"ok": False, "error": f"Set DASHBOARD_PASSWORD to at least {minimum} characters"})
            if hmac.compare_digest(supplied.encode(), expected.encode()):
                return self._json(200, {"ok": True, "token": _issue_token()})
            return self._json(401, {"ok": False, "error": "invalid password"})
        if not self._authorized():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        if path == "/api/config":
            try:
                bot_name, prefix = _validate_bot_config(body)
            except ValueError as error:
                return self._json(400, {"ok": False, "error": str(error)})
            with _CONFIG_LOCK:
                config = _read_config()
                config["botName"] = bot_name
                config["prefix"] = prefix
                try:
                    _write_config(config)
                except OSError as error:
                    add_log(f"[dashboard] configuration save failed: {type(error).__name__}", "ERROR")
                    return self._json(500, {"ok": False, "error": "Could not save configuration"})
                _CONFIG.update(config)
            add_log("Bot name and command prefix updated; restart required", "INFO")
            return self._json(
                200,
                {
                    "ok": True,
                    "config": _safe_config(),
                    "restartRequired": True,
                },
            )
        if path == "/api/commands":
            name = body.get("name")
            enabled = body.get("enabled")
            registrar = getattr(_BOT, "_lucifer_registrar", None)
            if not isinstance(name, str) or not isinstance(enabled, bool):
                return self._json(
                    400, {"ok": False, "error": "Command name and enabled flag are required"}
                )
            if registrar is None:
                return self._json(503, {"ok": False, "error": "Command registry unavailable"})
            command_name = name.strip().lower()
            if command_name not in registrar.registry:
                return self._json(404, {"ok": False, "error": "Unknown command"})
            with _CONFIG_LOCK:
                config = _read_config()
                current_disabled = config.get("disabledCommands", [])
                if not isinstance(current_disabled, list):
                    current_disabled = []
                disabled = {
                    str(item).strip().lower()
                    for item in current_disabled
                    if isinstance(item, str) and item.strip()
                }
                if enabled:
                    disabled.discard(command_name)
                else:
                    disabled.add(command_name)
                config["disabledCommands"] = sorted(disabled)
                try:
                    _write_config(config)
                except OSError as error:
                    add_log(f"[dashboard] command setting save failed: {type(error).__name__}", "ERROR")
                    return self._json(500, {"ok": False, "error": "Could not save command setting"})
                _CONFIG.update(config)
                registrar.disabled_commands = disabled
            add_log(
                f"Command {command_name} {'enabled' if enabled else 'disabled'}",
                "INFO",
            )
            return self._json(
                200,
                {
                    "ok": True,
                    "name": command_name,
                    "enabled": enabled,
                    "hotLoaded": True,
                },
            )
        if path == "/api/logout":
            token = self.headers.get("X-Lucifer-Token", "")
            with _TOKEN_LOCK: _TOKENS.pop(token, None)
            return self._json(200, {"ok": True})
        if path == "/api/admins":
            role = str(body.get("role", "admin")); uid = str(body.get("id", "")).strip()
            if not uid or len(uid) > 128 or not uid.isdigit():
                return self._json(400, {"ok": False, "error": "A numeric account ID is required"})
            if role not in ("admin", "superAdmin"):
                return self._json(400, {"ok": False, "error": "Invalid role"})
            with _CONFIG_LOCK:
                cfg = _read_config(); key = "admins" if role == "admin" else "superAdmins"
                values = [str(x) for x in cfg.get(key, []) if str(x).strip()]
                if uid not in values: values.append(uid)
                cfg[key] = values
                levels = cfg.get("adminLevels") if isinstance(cfg.get("adminLevels"), dict) else {}
                levels[uid] = 3 if role == "superAdmin" else 2
                cfg["adminLevels"] = levels
                _write_config(cfg)
                _CONFIG.update(cfg)
                reg = getattr(_BOT, "_lucifer_registrar", None)
                if reg:
                    reg.admins = frozenset(str(x) for x in cfg.get("admins", []))
                    reg.super_admins = frozenset(str(x) for x in cfg.get("superAdmins", []))
                    reg.admin_levels = {str(k): int(v) for k, v in cfg.get("adminLevels", {}).items()
                                        if str(v).isdigit() and 1 <= int(v) <= 3}
                import sys
                main_module = sys.modules.get("__main__")
                if main_module is not None:
                    main_module.ADMINS = frozenset(str(x) for x in cfg.get("admins", []))
                    main_module.SUPER_ADMINS = frozenset(str(x) for x in cfg.get("superAdmins", []))
            return self._json(200, {"ok": True, "config": _safe_config()})
        if path == "/api/admins/remove":
            uid = str(body.get("id", "")).strip()
            owner = str((_read_config().get("ownerGuard") or {}).get("ownerId") or os.environ.get("OWNER_ID", "")).strip()
            if not uid or uid == owner:
                return self._json(400, {"ok": False, "error": "Owner cannot be removed here"})
            with _CONFIG_LOCK:
                cfg = _read_config()
                for key in ("admins", "superAdmins"):
                    cfg[key] = [str(x) for x in cfg.get(key, []) if str(x) != uid]
                levels = cfg.get("adminLevels") if isinstance(cfg.get("adminLevels"), dict) else {}
                levels.pop(uid, None)
                cfg["adminLevels"] = levels
                _write_config(cfg); _CONFIG.update(cfg)
                reg = getattr(_BOT, "_lucifer_registrar", None)
                if reg:
                    reg.admins = frozenset(str(x) for x in cfg.get("admins", []))
                    reg.super_admins = frozenset(str(x) for x in cfg.get("superAdmins", []))
                    reg.admin_levels = {str(k): int(v) for k, v in cfg.get("adminLevels", {}).items()
                                        if str(v).isdigit() and 1 <= int(v) <= 3}
                import sys
                main_module = sys.modules.get("__main__")
                if main_module is not None:
                    main_module.ADMINS = frozenset(str(x) for x in cfg.get("admins", []))
                    main_module.SUPER_ADMINS = frozenset(str(x) for x in cfg.get("superAdmins", []))
            return self._json(200, {"ok": True, "config": _safe_config()})
        return self._json(404, {"ok": False, "error": "not found"})


def start_dashboard(
    bot: Any,
    config: dict[str, Any],
    *,
    session_restart_callback: Callable[[], bool] | None = None,
) -> None:
    global _SERVER, _BOT, _CONFIG, _SESSION_RESTART_CALLBACK
    _BOT, _CONFIG = bot, config
    _SESSION_RESTART_CALLBACK = session_restart_callback
    if os.environ.get("DASHBOARD_ENABLED", "1").lower() in {"0", "false", "no"}:
        add_log("Dashboard disabled by DASHBOARD_ENABLED", "WARN"); return
    host = os.environ.get("DASHBOARD_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("DASHBOARD_PORT", "5000")))
    try:
        _SERVER = ThreadingHTTPServer((host, port), Handler)
        _SERVER.daemon_threads = True
        thread = threading.Thread(target=_SERVER.serve_forever, name="lucifer-dashboard", daemon=True)
        thread.start()
        add_log(f"Dashboard listening on {host}:{port}", "SUCCESS")
        minimum = _minimum_dashboard_password_length()
        if len(os.environ.get("DASHBOARD_PASSWORD", "")) < minimum:
            add_log(f"Set DASHBOARD_PASSWORD ({minimum}+ chars) before exposing the dashboard", "WARN")
    except OSError as exc:
        add_log(f"Dashboard could not start: {type(exc).__name__}", "ERROR")
