"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    guilds: [],
    csrf: "",
    authenticated: null,
    loading: false,
    loaded: false,
    failed: false,
    signingOut: false,
    filter: "all",
  };
  const inviteBase =
    "https://discord.com/oauth2/authorize?client_id=1485587541129429052";
  const escape = (value) =>
    String(value ?? "").replace(
      /[&<>"']/g,
      (char) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[char],
    );
  const icon = (name) =>
    `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  function imageUrl(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" ? url.href : "";
    } catch (_) {
      return "";
    }
  }
  async function request(path, method = "GET") {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 45000);
    try {
      const response = await fetch(path, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal,
        headers: {
          Accept: "application/json",
          ...(method !== "GET" ? { "X-CSRF-Token": state.csrf } : {}),
        },
      });
      if (response.status === 401) expireSession();
      const payload = await response.json().catch(() => {
        throw new Error("The dashboard returned an unexpected response. Try refreshing.");
      });
      if (!response.ok)
        throw new Error(
          payload.error || "Could not load your servers. Please try again.",
        );
      return payload;
    } catch (error) {
      if (error.name === "AbortError")
        throw new Error("The request timed out. Try refreshing your servers.");
      if (error instanceof TypeError)
        throw new Error("Could not reach the dashboard. Check your connection and try again.");
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }
  function expireSession() {
    state.authenticated = false;
    state.csrf = "";
    state.guilds = [];
    state.loaded = false;
    $("servers-logout").disabled = true;
    updateProfile(null);
    render();
  }
  function showError(message) {
    const notice = $("servers-error");
    notice.textContent = message;
    if (state.authenticated === false) {
      const signIn = document.createElement("a");
      signIn.href = "/login";
      signIn.textContent = "Sign in with Discord";
      notice.append(" ", signIn);
    }
    notice.hidden = false;
  }
  function updateProfile(user) {
    $("servers-user-name").textContent =
      user?.display_name || user?.username || "Discord account";
    $("servers-user-handle").textContent = user?.username
      ? `@${user.username}`
      : state.authenticated === false ? "Not signed in" : "Signed in with Discord";
    const avatar = $("servers-user-avatar");
    const url = imageUrl(user?.avatar_url);
    avatar.textContent = url
      ? ""
      : (user?.display_name || user?.username || "?")
          .trim()
          .slice(0, 1)
          .toUpperCase();
    avatar.style.backgroundImage = url
      ? `url("${url.replaceAll('"', "%22")}")`
      : "none";
  }
  function inviteUrl(guildId) {
    const url = new URL(inviteBase);
    url.searchParams.set("guild_id", guildId);
    url.searchParams.set("disable_guild_select", "true");
    return url.href;
  }
  function render() {
    const query = $("servers-search").value.trim().toLowerCase();
    const manageable = state.guilds.filter(
      (guild) => guild.can_manage && guild.bot_installed,
    );
    const inviteable = state.guilds.filter(
      (guild) => guild.can_manage && !guild.bot_installed,
    );
    $("servers-count-all").textContent = state.loaded ? state.guilds.length : "—";
    $("servers-count-manage").textContent = state.loaded ? manageable.length : "—";
    $("servers-count-invite").textContent = state.loaded ? inviteable.length : "—";
    const guilds = state.guilds.filter(
      (guild) =>
        (!query || guild.name.toLowerCase().includes(query)) &&
        (state.filter === "all" ||
          (state.filter === "manage"
            ? guild.can_manage && guild.bot_installed
            : guild.can_manage && !guild.bot_installed)),
    );
    $("servers-grid").innerHTML = guilds
      .map((guild) => {
        const source = imageUrl(guild.icon_url);
        const avatar = source
          ? `<img class="server-card-avatar" src="${escape(source)}" alt="" loading="lazy"/>`
          : `<div class="server-card-avatar server-initials" aria-hidden="true">${escape(guild.name.trim().slice(0, 2).toUpperCase())}</div>`;
        const badge = guild.bot_installed
          ? '<span class="badge good"><i class="status-dot"></i>SSupport installed</span>'
          : '<span class="badge off">Not installed</span>';
        const action = !guild.can_manage
          ? '<button class="button secondary" type="button" disabled>Administrator required</button>'
          : guild.bot_installed
            ? `<a class="button primary" data-manage-guild="${escape(guild.id)}" href="/dashboard?guild_id=${encodeURIComponent(guild.id)}">Manage server${icon("arrow")}</a>`
            : `<a class="button secondary" data-invite-guild="${escape(guild.id)}" href="${escape(inviteUrl(guild.id))}" target="_blank" rel="noopener noreferrer">${icon("plus")}Invite SSupport</a>`;
        return `<article class="server-card" data-guild-id="${escape(guild.id)}"><div class="server-card-top">${avatar}${badge}</div><h2>${escape(guild.name)}</h2><p>${guild.member_count !== null && guild.member_count !== undefined ? `${Number(guild.member_count).toLocaleString()} members` : guild.can_manage ? "Your server workspace" : "A community you belong to"}</p><div class="server-card-action">${action}</div></article>`;
      })
      .join("");
    $("servers-result-count").textContent = state.loaded
      ? `${guilds.length} ${guilds.length === 1 ? "server" : "servers"} shown.${state.failed ? " Refresh failed; showing the last loaded list." : ""}`
      : "";
    $("servers-empty").hidden =
      guilds.length > 0 || state.loading || state.failed || !state.loaded;
    $("servers-empty-title").textContent = state.guilds.length
      ? "No matching servers"
      : "No servers to show yet";
    $("servers-empty-text").textContent = state.guilds.length
      ? "Try another search, or choose a different server filter."
      : "No Discord servers were returned for this account. Join a server or switch Discord accounts, then sign in again.";
    $("servers-empty-reset").hidden = !state.guilds.length;
    document.querySelectorAll("[data-server-filter]").forEach((button) => {
      const active = button.dataset.serverFilter === state.filter;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }
  async function load() {
    if (state.loading || state.signingOut) return;
    state.loading = true;
    state.failed = false;
    $("servers-refresh").disabled = true;
    $("servers-error").hidden = true;
    $("servers-loading").hidden = false;
    $("servers-empty").hidden = true;
    try {
      const session = await request("/api/session");
      if (state.signingOut) return;
      if (session.authenticated !== true) {
        expireSession();
        throw new Error("Your session has expired.");
      }
      state.authenticated = true;
      state.csrf = session.csrf_token || "";
      updateProfile(session.user);
      $("servers-logout").disabled = !state.csrf;
      const payload = await request("/api/servers");
      if (state.signingOut) return;
      state.guilds = payload.guilds || [];
      state.csrf = payload.csrf_token || state.csrf;
      state.loaded = true;
      updateProfile(payload.user);
    } catch (error) {
      if (!state.signingOut) {
        state.failed = true;
        showError(error.message);
      }
    } finally {
      state.loading = false;
      $("servers-loading").hidden = true;
      $("servers-refresh").disabled = false;
      render();
    }
  }
  document.querySelectorAll("[data-server-filter]").forEach((button) =>
    button.addEventListener("click", () => {
      state.filter = button.dataset.serverFilter;
      render();
    }),
  );
  $("servers-empty-reset").addEventListener("click", () => {
    state.filter = "all";
    $("servers-search").value = "";
    render();
  });
  $("servers-search").addEventListener("input", render);
  $("servers-refresh").addEventListener("click", load);
  $("servers-logout").addEventListener("click", async () => {
    if (state.signingOut || !state.csrf) return;
    state.signingOut = true;
    $("servers-logout").disabled = true;
    try {
      await request("/api/logout", "POST");
      window.location.assign("/");
    } catch (error) {
      state.signingOut = false;
      showError(error.message);
      $("servers-logout").disabled = !state.csrf;
    }
  });
  $("servers-logout").disabled = true;
  load();
})();
