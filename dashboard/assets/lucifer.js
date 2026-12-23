(() => {
  "use strict";

  const $ = (selector) => document.querySelector(selector);
  const root = document.documentElement;
  let token = sessionStorage.getItem("lucifer-token") || "";
  let toastTimer;

  const safeGet = (key, fallback) => {
    try {
      return localStorage.getItem(key) || fallback;
    } catch {
      return fallback;
    }
  };
  const safeSet = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch {
      // The theme remains usable for this page even when storage is disabled.
    }
  };
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[char]);

  function toast(message, isError = false) {
    const element = $("#toast");
    element.textContent = message;
    element.classList.toggle("error", isError);
    element.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => element.classList.remove("visible"), 3200);
  }

  async function api(path, options = {}) {
    const headers = {
      "Content-Type": "application/json",
      "X-Lucifer-Token": token,
      ...(options.headers || {}),
    };
    const response = await fetch(path, { ...options, headers });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error(`Unexpected response (${response.status})`);
    }
    if (response.status === 401 && path !== "/api/login") {
      logout(false);
      throw new Error("Session expired. Please sign in again.");
    }
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }
    return data;
  }

  function logout(callApi = true) {
    if (callApi && token) {
      api("/api/logout", { method: "POST", body: "{}" }).catch(() => {});
    }
    token = "";
    sessionStorage.removeItem("lucifer-token");
    $("#app").classList.add("hidden");
    $("#login").classList.remove("hidden");
    $("#password").focus();
  }

  const titles = {
    overview: "Overview",
    messenger: "Messenger",
    session: "Account session",
    logs: "Live Console",
    commands: "Commands",
    admins: "Administrators",
    settings: "Configuration",
  };

  function showPage(id) {
    if (!titles[id]) return;
    document.querySelectorAll(".page").forEach((page) => {
      page.classList.toggle("hidden", page.id !== id);
    });
    document.querySelectorAll(".nav").forEach((button) => {
      button.classList.toggle("active", button.dataset.page === id);
      if (button.dataset.page === id) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    $("#pageTitle").textContent = titles[id];
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function applyAppearance(theme, wallpaper) {
    root.dataset.theme = theme === "dark" ? "dark" : "light";
    root.dataset.wallpaper = wallpaper || "aero";
    $("#themeSelect").value = root.dataset.theme;
    $("#wallpaperSelect").value = root.dataset.wallpaper;
    $("#customColorLabel").classList.toggle(
      "hidden",
      root.dataset.wallpaper !== "custom",
    );
    const dark = root.dataset.theme === "dark";
    $("#themeToggle").textContent = dark ? "☀" : "☾";
    $("#themeToggle").setAttribute(
      "aria-label",
      dark ? "Switch to light theme" : "Switch to dark theme",
    );
    $("#themeToggle").title = dark ? "Light theme" : "Dark theme";
  }

  const savedColor = safeGet("lucifer-custom-color", "#4e9bd4");
  root.style.setProperty("--custom-wallpaper", savedColor);
  applyAppearance(
    safeGet("lucifer-theme", "light"),
    safeGet("lucifer-wallpaper", "aero"),
  );
  $("#customColor").value = savedColor;

  $("#themeToggle").addEventListener("click", () => {
    const theme = root.dataset.theme === "dark" ? "light" : "dark";
    safeSet("lucifer-theme", theme);
    applyAppearance(theme, root.dataset.wallpaper);
  });
  $("#themeSelect").addEventListener("change", (event) => {
    safeSet("lucifer-theme", event.target.value);
    applyAppearance(event.target.value, root.dataset.wallpaper);
  });
  $("#wallpaperSelect").addEventListener("change", (event) => {
    safeSet("lucifer-wallpaper", event.target.value);
    applyAppearance(root.dataset.theme, event.target.value);
  });
  $("#customColor").addEventListener("input", (event) => {
    root.style.setProperty("--custom-wallpaper", event.target.value);
    safeSet("lucifer-custom-color", event.target.value);
  });

  document.querySelectorAll("[data-page]").forEach((button) => {
    button.addEventListener("click", () => showPage(button.dataset.page));
  });
  document.querySelectorAll("[data-go]").forEach((button) => {
    button.addEventListener("click", () => showPage(button.dataset.go));
  });

  $("#loginForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    const error = $("#loginError");
    error.textContent = "";
    button.disabled = true;
    button.textContent = "Signing in…";
    try {
      const result = await api("/api/login", {
        method: "POST",
        headers: {},
        body: JSON.stringify({ password: $("#password").value }),
      });
      token = result.token;
      sessionStorage.setItem("lucifer-token", token);
      $("#password").value = "";
      $("#login").classList.add("hidden");
      $("#app").classList.remove("hidden");
      await refreshAll();
      showPage("overview");
    } catch (err) {
      error.textContent = err.message;
    } finally {
      button.disabled = false;
      button.innerHTML = 'Unlock dashboard <span aria-hidden="true">→</span>';
    }
  });
  $("#logout").addEventListener("click", () => logout());

  async function refreshStats() {
    const result = await api("/api/stats");
    const stats = result.stats;
    const config = result.config;
    $("#connection").textContent = stats.connection;
    $("#commandsCount").textContent = stats.commands;
    $("#memory").textContent = `${stats.memory_mb} MB`;
    $("#e2ee").textContent = stats.e2ee;
    const pill = $("#statusPill");
    pill.classList.toggle("online", stats.status === "online");
    pill.querySelector("span:last-child").textContent = stats.status;

    $("#messengerConnection").textContent = stats.connection;
    $("#messengerName").textContent = config.botName;
    $("#messengerE2ee").textContent = config.e2ee ? "Enabled" : "Disabled";
    $("#messengerMqtt").textContent = config.mqtt ? "Enabled" : "Disabled";
    const isDemo = stats.mode === "demo";
    $("#messengerMode").textContent = isDemo
      ? "Demo mode · no Messenger session is connected"
      : `Runtime status · ${stats.status}`;
    $("#messengerBadge").textContent = isDemo ? "No session" : "Session loaded";

    if (!$("#configForm").dataset.dirty) {
      $("#botName").value = config.botName || "";
      $("#prefix").value = config.prefix || ".";
    }
    const pairs = [
      ["Bot name", config.botName],
      ["Version", config.version],
      ["Prefix", config.prefix],
      ["E2EE", config.e2ee ? "Enabled" : "Disabled"],
      ["MQTT", config.mqtt ? "Enabled" : "Disabled"],
      ["Owner configured", config.ownerConfigured ? "Yes" : "No"],
    ];
    $("#settingsGrid").innerHTML = pairs
      .map(
        ([label, value]) =>
          `<div class="setting"><small>${esc(label)}</small><b>${esc(value)}</b></div>`,
      )
      .join("");
    renderAdmins(config);
  }

  async function refreshLogs() {
    const result = await api("/api/logs");
    const html = result.logs
      .map(
        (entry) =>
          `<div class="consoleline"><small>${new Date(entry.ts * 1000).toLocaleTimeString()}</small><b>${esc(entry.level)}</b> ${esc(entry.line)}</div>`,
      )
      .join("");
    $("#console").innerHTML = html || '<div class="consoleline">No logs yet.</div>';
    $("#console").scrollTop = $("#console").scrollHeight;
    $("#recentLogs").innerHTML =
      result.logs
        .slice(-5)
        .reverse()
        .map(
          (entry) =>
            `<div class="logrow"><small>${new Date(entry.ts * 1000).toLocaleTimeString()}</small><span>${esc(entry.line)}</span></div>`,
        )
        .join("") || '<div class="hint">No activity yet.</div>';
  }

  async function refreshSession() {
    const result = await api("/api/session/status");
    const session = result.session;
    $("#sessionSource").textContent = session.source;
    $("#sessionValidity").textContent =
      session.valid === true
        ? "Valid"
        : session.valid === false
          ? "Invalid or unavailable"
          : session.configured
            ? "Configured externally"
            : "Not configured";
    $("#sessionCookieCount").textContent =
      session.cookieCount || (session.configured ? "External" : "—");
    $("#sessionStorageHint").textContent = session.persistentPathConfigured
      ? "APPSTATE_FILE is configured. Confirm it points to persistent private storage on your host."
      : "APPSTATE_FILE is not set; the default appstate.json may be lost on redeploy. Set a path on persistent private storage before uploading.";
    $("#sessionRestartBadge").textContent = session.restartOnUploadEnabled
      ? "Auto-restart enabled"
      : "Manual restart required";
  }

  async function refreshCommands() {
    const result = await api("/api/commands");
    const commands = result.commands;
    $("#commandTotal").textContent = `${commands.length} command${commands.length === 1 ? "" : "s"}`;
    $("#commandList").innerHTML =
      commands
        .map(
          (command) =>
            `<div class="rowitem"><div><b>${esc(command.name)}</b><div class="meta">${esc(command.category)} · ${esc(command.description || "")} · ${command.admin_only ? "Admin" : "Public"}</div></div><button class="command-toggle ${command.enabled ? "enabled" : ""}" type="button" data-command="${esc(command.name)}" data-enabled="${Boolean(command.enabled)}" aria-pressed="${Boolean(command.enabled)}">${command.enabled ? "Enabled" : "Disabled"}</button></div>`,
        )
        .join("") || '<div class="hint">No registered commands.</div>';
    document.querySelectorAll("[data-command]").forEach((button) => {
      button.addEventListener("click", async () => {
        const enabled = button.dataset.enabled !== "true";
        button.disabled = true;
        button.textContent = "Saving…";
        try {
          await api("/api/commands", {
            method: "POST",
            body: JSON.stringify({
              name: button.dataset.command,
              enabled,
            }),
          });
          await refreshCommands();
          toast(`Command ${enabled ? "enabled" : "disabled"} and hot-loaded.`);
        } catch (err) {
          toast(err.message, true);
          await refreshCommands().catch(() => {});
        }
      });
    });
  }

  function renderAdmins(config) {
    const levels = config.adminLevels || {};
    const rows = [
      ...config.superAdmins.map((id) => ({
        id,
        role: "Super administrator · Lv3",
      })),
      ...config.admins
        .filter((id) => !config.superAdmins.includes(id))
        .map((id) => ({
          id,
          role: `Administrator · Lv${levels[id] || 2}`,
        })),
    ];
    if (config.ownerConfigured) {
      rows.unshift({ id: "Configured separately", role: "Owner" });
    }
    $("#adminList").innerHTML =
      rows
        .map(
          (row) =>
            `<div class="rowitem"><div><b>${esc(row.id)}</b><div class="meta">${esc(row.role)}</div></div>${
              row.id === "Configured separately"
                ? ""
                : `<button class="remove" data-remove="${esc(row.id)}" type="button">Remove</button>`
            }</div>`,
        )
        .join("") ||
      '<div class="hint">No administrators configured. Admin commands remain locked.</div>';

    document.querySelectorAll("[data-remove]").forEach((button) => {
      button.addEventListener("click", async () => {
        if (!window.confirm("Remove this administrator?")) return;
        button.disabled = true;
        try {
          await api("/api/admins/remove", {
            method: "POST",
            body: JSON.stringify({ id: button.dataset.remove }),
          });
          await refreshStats();
          toast("Administrator removed.");
        } catch (err) {
          toast(err.message, true);
        } finally {
          button.disabled = false;
        }
      });
    });
  }

  $("#adminForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true;
    try {
      await api("/api/admins", {
        method: "POST",
        body: JSON.stringify({
          id: $("#adminId").value.trim(),
          role: $("#adminRole").value,
        }),
      });
      $("#adminId").value = "";
      await refreshStats();
      toast("Administrator access updated.");
    } catch (err) {
      toast(err.message, true);
    } finally {
      button.disabled = false;
    }
  });

  $("#configForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true;
    try {
      const result = await api("/api/config", {
        method: "POST",
        body: JSON.stringify({
          botName: $("#botName").value.trim(),
          prefix: $("#prefix").value,
        }),
      });
      $("#botName").value = result.config.botName;
      $("#prefix").value = result.config.prefix;
      delete $("#configForm").dataset.dirty;
      await refreshStats();
      toast("Configuration saved. Restart Lucifer to apply it.");
    } catch (err) {
      toast(err.message, true);
    } finally {
      button.disabled = false;
    }
  });
  $("#configForm").addEventListener("input", () => {
    $("#configForm").dataset.dirty = "true";
  });

  $("#sessionFile").addEventListener("change", async () => {
    const file = $("#sessionFile").files[0];
    if (!file) return;
    if (file.size > 256 * 1024) {
      $("#sessionFile").value = "";
      toast("Session file exceeds the 256 KB limit.", true);
      return;
    }
    try {
      $("#appstateInput").value = await file.text();
      toast("Session loaded locally. It has not been uploaded yet.");
    } catch {
      toast("Could not read the selected file.", true);
    }
  });

  $("#sessionForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!window.confirm("Replace the bot's current account session?")) return;
    const button = $("#sessionSubmit");
    button.disabled = true;
    button.textContent = "Validating…";
    try {
      const result = await api("/api/session", {
        method: "POST",
        body: JSON.stringify({
          appstate: $("#appstateInput").value,
          dashboardPassword: $("#sessionPassword").value,
        }),
      });
      if (!result.restartScheduled) await refreshSession();
      const backupNote = result.backupUpdated
        ? ""
        : " Previous session backup could not be replaced.";
      toast(
        `${result.restartScheduled
          ? `Session saved (${result.cookieCount} cookies). Bot restart scheduled.`
          : `Session saved (${result.cookieCount} cookies). Restart the bot from your host panel.`}${backupNote}`,
        !result.backupUpdated,
      );
    } catch (err) {
      toast(err.message, true);
    } finally {
      $("#appstateInput").value = "";
      $("#sessionPassword").value = "";
      $("#sessionFile").value = "";
      button.disabled = false;
      button.textContent = "Validate and replace session";
    }
  });

  $("#refreshLogs").addEventListener("click", () => {
    refreshLogs().catch((err) => toast(err.message, true));
  });

  async function refreshAll() {
    await Promise.all([
      refreshStats(),
      refreshLogs(),
      refreshCommands(),
      refreshSession(),
    ]);
  }

  let refreshInProgress = false;
  setInterval(async () => {
    if (!token || refreshInProgress) return;
    refreshInProgress = true;
    try {
      await Promise.all([refreshStats(), refreshLogs()]);
    } catch (err) {
      toast(err.message, true);
    } finally {
      refreshInProgress = false;
    }
  }, 5000);

  if (token) {
    api("/api/auth-check")
      .then(async () => {
        $("#login").classList.add("hidden");
        $("#app").classList.remove("hidden");
        await refreshAll();
      })
      .catch(() => {});
  }
})();
