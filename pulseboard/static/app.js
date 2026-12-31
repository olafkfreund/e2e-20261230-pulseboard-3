// Pulseboard web page. Plain JavaScript, no dependencies.
// All user-supplied text is inserted with textContent, never as HTML.
"use strict";

(function () {
  const REFRESH_MS = 3000;

  const els = {
    updated: document.getElementById("updated"),
    error: document.getElementById("error"),
    errorText: document.getElementById("error-text"),
    errorClose: document.getElementById("error-close"),
    summary: document.getElementById("summary"),
    form: document.getElementById("add-form"),
    addButton: document.getElementById("add-button"),
    rows: document.getElementById("monitor-rows"),
    noMonitors: document.getElementById("no-monitors"),
    incidents: document.getElementById("incident-list"),
    noIncidents: document.getElementById("no-incidents"),
  };

  let refreshTimer = null;
  let refreshing = false;

  // -- HTTP ----------------------------------------------------------------

  class ApiError extends Error {}

  function describeDetail(detail, status) {
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((d) => (d && typeof d === "object" ? d.msg || JSON.stringify(d) : String(d)))
        .join("; ");
    }
    if (detail && typeof detail === "object") return JSON.stringify(detail);
    return "Request failed with status " + status;
  }

  async function api(method, path, body) {
    const options = { method, headers: { Accept: "application/json" } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let resp;
    try {
      resp = await fetch(path, options);
    } catch (err) {
      throw new ApiError("Cannot reach the Pulseboard service.");
    }
    if (resp.status === 204) return null;
    let data = null;
    try {
      data = await resp.json();
    } catch (err) {
      data = null;
    }
    if (!resp.ok) {
      throw new ApiError(describeDetail(data && data.detail, resp.status));
    }
    return data;
  }

  // -- messages ------------------------------------------------------------

  function showError(message) {
    els.errorText.textContent = message;
    els.error.hidden = false;
  }

  function clearError() {
    els.errorText.textContent = "";
    els.error.hidden = true;
  }

  els.errorClose.addEventListener("click", clearError);

  // -- formatting ----------------------------------------------------------

  function formatTime(iso) {
    if (!iso) return "never";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleString();
  }

  function formatAgo(iso) {
    if (!iso) return "";
    const seconds = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    if (seconds < 60) return seconds + "s ago";
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return minutes + " min ago";
    const hours = Math.round(minutes / 60);
    if (hours < 48) return hours + " h ago";
    return Math.round(hours / 24) + " days ago";
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // -- rendering -----------------------------------------------------------

  function renderSummary(summary) {
    for (const node of els.summary.querySelectorAll("[data-key]")) {
      const value = summary[node.dataset.key];
      node.textContent = typeof value === "number" ? String(value) : "–";
    }
  }

  function actionButton(label, className, handler) {
    const button = el("button", className, label);
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await handler();
        clearError();
      } catch (err) {
        showError(err.message || String(err));
      } finally {
        button.disabled = false;
        await refresh();
      }
    });
    return button;
  }

  function renderMonitors(monitors) {
    const fragment = document.createDocumentFragment();
    for (const m of monitors) {
      const tr = el("tr");
      tr.dataset.id = String(m.id);

      const stateKey = m.paused ? "paused" : m.state;
      const stateCell = el("td");
      stateCell.appendChild(el("span", "badge " + stateKey, stateKey));
      tr.appendChild(stateCell);

      tr.appendChild(el("td", "name", m.name));
      tr.appendChild(el("td", "url", m.url));
      tr.appendChild(el("td", "interval", m.interval_seconds + "s / " + m.timeout_seconds + "s"));

      const checked = el("td", "checked", formatTime(m.last_checked_at));
      if (m.last_checked_at) checked.title = m.last_checked_at;
      tr.appendChild(checked);

      const actions = el("td", "actions");
      if (m.paused) {
        actions.appendChild(
          actionButton("Resume", "secondary small", () =>
            api("POST", "/api/monitors/" + m.id + "/resume"))
        );
      } else {
        actions.appendChild(
          actionButton("Pause", "secondary small", () =>
            api("POST", "/api/monitors/" + m.id + "/pause"))
        );
      }
      actions.appendChild(
        actionButton("Delete", "danger small", async () => {
          if (!window.confirm('Delete monitor "' + m.name + '" and its history?')) return;
          await api("DELETE", "/api/monitors/" + m.id);
        })
      );
      tr.appendChild(actions);
      fragment.appendChild(tr);
    }
    els.rows.replaceChildren(fragment);
    els.noMonitors.hidden = monitors.length > 0;
  }

  function renderIncidents(incidents, monitors) {
    const names = new Map(monitors.map((m) => [m.id, m.name]));
    const fragment = document.createDocumentFragment();
    for (const inc of incidents) {
      const li = el("li");
      li.dataset.id = String(inc.id);
      li.appendChild(el("span", "name", names.get(inc.monitor_id) || "Monitor " + inc.monitor_id));
      li.appendChild(el("span", "since", "down since " + formatTime(inc.started_at)));
      li.appendChild(el("span", "since", "(" + formatAgo(inc.started_at) + ")"));
      fragment.appendChild(li);
    }
    els.incidents.replaceChildren(fragment);
    els.noIncidents.hidden = incidents.length > 0;
  }

  // -- refresh loop --------------------------------------------------------

  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    try {
      const [monitors, incidents, summary] = await Promise.all([
        api("GET", "/api/monitors"),
        api("GET", "/api/incidents?open=true"),
        api("GET", "/api/summary"),
      ]);
      renderSummary(summary);
      renderMonitors(monitors);
      renderIncidents(incidents, monitors);
      els.updated.textContent = "Updated " + new Date().toLocaleTimeString();
    } catch (err) {
      els.updated.textContent = "Update failed: " + (err.message || String(err));
    } finally {
      refreshing = false;
    }
  }

  function startRefreshLoop() {
    if (refreshTimer !== null) clearInterval(refreshTimer);
    refreshTimer = setInterval(refresh, REFRESH_MS);
  }

  // -- add form ------------------------------------------------------------

  function readNumber(form, name) {
    const raw = form.elements[name].value.trim();
    if (raw === "") return undefined;
    const num = Number(raw);
    return Number.isFinite(num) ? num : raw;
  }

  els.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = els.form;
    const body = {
      name: form.elements.name.value,
      url: form.elements.url.value.trim(),
    };
    const interval = readNumber(form, "interval_seconds");
    const timeout = readNumber(form, "timeout_seconds");
    if (interval !== undefined) body.interval_seconds = interval;
    if (timeout !== undefined) body.timeout_seconds = timeout;

    els.addButton.disabled = true;
    try {
      await api("POST", "/api/monitors", body);
      clearError();
      form.elements.name.value = "";
      form.elements.url.value = "";
      form.elements.name.focus();
    } catch (err) {
      showError(err.message || String(err));
    } finally {
      els.addButton.disabled = false;
      await refresh();
    }
  });

  refresh();
  startRefreshLoop();
})();
