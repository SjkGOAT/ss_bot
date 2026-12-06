"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const state = { guilds: [], csrf: "", loading: false, filter: "all" };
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
    const response = await fetch(path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...(method !== "GET" ? { "X-CSRF-Token": state.csrf } : {}),
      },
    });
    if (response.status === 401) {
      window.location.assign("/login");
      throw new Error("Your session has expired. Sign in with Discord again.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok)
      throw new Error(
        payload.error || "Could not load your servers. Please try again.",
      );
    return payload;
  }
  function updateProfile(user) {
    $("servers-user-name").textContent =
      user?.display_name || user?.username || "Discord account";
    $("servers-user-handle").textContent = user?.username
      ? `@${user.username}`
      : "Signed in with Discord";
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
    $("servers-count-all").textContent = state.guilds.length;
    $("servers-count-manage").textContent = manageable.length;
    $("servers-count-invite").textContent = inviteable.length;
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
    $("servers-result-count").textContent = `${guilds.length} servers shown.`;
    $("servers-empty").hidden = guilds.length > 0 || state.loading;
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
    if (state.loading) return;
    state.loading = true;
    $("servers-refresh").disabled = true;
    $("servers-error").hidden = true;
    $("servers-loading").hidden = false;
    $("servers-empty").hidden = true;
    try {
      const payload = await request("/api/servers");
      state.guilds = payload.guilds || [];
      state.csrf = payload.csrf_token || "";
      updateProfile(payload.user);
    } catch (error) {
      $("servers-error").textContent = error.message;
      $("servers-error").hidden = false;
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
    if (state.loading) return;
    $("servers-logout").disabled = true;
    try {
      await request("/api/logout", "POST");
      window.location.assign("/");
    } catch (error) {
      $("servers-error").textContent = error.message;
      $("servers-error").hidden = false;
      $("servers-logout").disabled = false;
    }
  });
  load();
})();
