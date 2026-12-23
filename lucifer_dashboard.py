"""Lucifer Web Control Center: stdlib-only dashboard with authenticated APIs.

The dashboard is deliberately read-mostly. It exposes health, safe metrics,
recent logs, command metadata and role administration; it never exposes session
cookies, appstate contents, private message bodies, or raw exception payloads.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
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
        "name": "Lucifer", "status": "starting", "uptime": round(time.time() - _STARTED_AT),
        "memory_mb": 0, "commands": 0, "connection": "unknown",
        "e2ee": "configured", "prefix": str(_CONFIG.get("prefix", ".")),
    }
    if bot is None:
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
    result["e2ee"] = "enabled" if bool(_CONFIG.get("e2ee", False)) and os.environ.get("ENABLE_E2EE", "1") != "0" else "disabled"
    result["prefix"] = str(_CONFIG.get("prefix", "."))
    return result


def _safe_config() -> dict[str, Any]:
    cfg = _read_config()
    return {
        "botName": cfg.get("botName", "Lucifer"),
        "version": cfg.get("version", "1.0.0"),
        "prefix": cfg.get("prefix", "."),
        "e2ee": bool(cfg.get("e2ee", False)),
        "mqtt": bool(cfg.get("mqtt", True)),
        "admins": [str(x) for x in cfg.get("admins", []) if str(x).strip()],
        "superAdmins": [str(x) for x in cfg.get("superAdmins", []) if str(x).strip()],
        "adminLevels": {str(k): int(v) for k, v in ((cfg.get("adminLevels") if isinstance(cfg.get("adminLevels"), dict) else {})).items()
                        if str(v).isdigit() and 1 <= int(v) <= 3},
        "adminOnly": bool((cfg.get("adminOnly") or {}).get("enable", False)),
        "ownerConfigured": bool(str((cfg.get("ownerGuard") or {}).get("ownerId") or os.environ.get("OWNER_ID", "")).strip()),
        "dashboard": {"enabled": True},
    }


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

    def _body(self) -> dict[str, Any]:
        length = min(int(self.headers.get("Content-Length", "0") or 0), 16_384)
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
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers(); self.wfile.write(raw); return
        if path.startswith("/assets/"):
            rel = path.removeprefix("/assets/")
            asset = (ROOT / "dashboard" / "assets" / rel).resolve()
            base = (ROOT / "dashboard" / "assets").resolve()
            if base not in asset.parents or not asset.is_file():
                return self._json(404, {"ok": False})
            raw = asset.read_bytes(); mime = "text/css; charset=utf-8" if asset.suffix == ".css" else "application/javascript; charset=utf-8"
            self.send_response(200); self.send_header("Content-Type", mime); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw); return
        if path == "/api/auth-check":
            return self._json(200 if self._authorized() else 401, {"ok": self._authorized()})
        if not self._authorized():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        if path == "/api/stats":
            return self._json(200, {"ok": True, "stats": _snapshot(), "config": _safe_config()})
        if path == "/api/logs":
            with _LOG_LOCK: logs = list(LOGS)[-200:]
            return self._json(200, {"ok": True, "logs": logs})
        if path == "/api/commands":
            reg = getattr(_BOT, "_lucifer_registrar", None)
            registry = getattr(reg, "registry", {})
            return self._json(200, {"ok": True, "commands": list(registry.values())})
        if path == "/api/admins":
            return self._json(200, {"ok": True, "config": _safe_config()})
        return self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._body()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid JSON"})
        if path == "/api/login":
            expected = os.environ.get("DASHBOARD_PASSWORD", "")
            supplied = str(body.get("password", ""))
            if len(expected) < 12:
                return self._json(503, {"ok": False, "error": "Set DASHBOARD_PASSWORD to at least 12 characters"})
            if hmac.compare_digest(supplied.encode(), expected.encode()):
                return self._json(200, {"ok": True, "token": _issue_token()})
            return self._json(401, {"ok": False, "error": "invalid password"})
        if not self._authorized():
            return self._json(401, {"ok": False, "error": "unauthorized"})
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


def start_dashboard(bot: Any, config: dict[str, Any]) -> None:
    global _SERVER, _BOT, _CONFIG
    _BOT, _CONFIG = bot, config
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
        if len(os.environ.get("DASHBOARD_PASSWORD", "")) < 12:
            add_log("Set DASHBOARD_PASSWORD (12+ chars) before exposing the dashboard", "WARN")
    except OSError as exc:
        add_log(f"Dashboard could not start: {type(exc).__name__}", "ERROR")
