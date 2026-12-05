"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const fields = Array.from(document.querySelectorAll("[data-field]"));
  const state = {
    authenticated: false,
    csrf: "",
    bot: {},
    guilds: [],
    guildId: "",
    data: null,
    saved: null,
    draft: null,
    event: "welcome",
    dirty: false,
    loading: false,
    saving: false,
    testing: false,
    refreshing: false,
    loadVersion: 0,
    editVersion: 0,
    focusedField: "content",
    lastSaved: null,
  };

  class ApiError extends Error {
    constructor(message, status) {
      super(message);
      this.status = status;
    }
  }

  async function api(path, options = {}) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(path, {
        method: options.method || "GET",
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          Accept: "application/json",
          ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...(state.csrf ? { "X-CSRF-Token": state.csrf } : {}),
        },
        ...(options.body ? { body: JSON.stringify(options.body) } : {}),
        signal: controller.signal,
      });
      let payload;
      try {
        payload = await response.json();
      } catch (_) {
        throw new ApiError("The dashboard returned an unexpected response. Please try again.", response.status);
      }
      if (!response.ok) {
        if (response.status === 401 && path !== "/api/login") showLogin();
        throw new ApiError(payload.error || "The request could not be completed.", response.status);
      }
      return payload;
    } catch (error) {
      if (error.name === "AbortError")
        throw new ApiError("The bot took too long to respond. Your edits are still here; please try again.", 504);
      if (error instanceof ApiError) throw error;
      throw new ApiError("Could not reach the dashboard. Check that the bot is running, then try again.", 0);
    } finally {
      window.clearTimeout(timeout);
    }
  }

  function notice(message, kind = "success", reload = false) {
    $("notice-text").textContent = message;
    $("notice").className = `notice ${kind}`;
    $("notice-reload").hidden = !reload;
    $("notice").hidden = false;
  }

  function clearNotice() {
    $("notice").hidden = true;
  }
  function showLogin() {
    state.authenticated = false;
    $("boot-screen").hidden = true;
    $("workspace").hidden = true;
    $("login-screen").hidden = false;
    closeNavigation();
  }

  function setAvatar(element, name, url) {
    element.textContent = (name || "S").trim().slice(0, 1).toUpperCase();
    const safe = safeImage(url);
    element.style.backgroundImage = safe ? `url("${safe.replaceAll('"', "%22")}")` : "none";
    if (safe) element.textContent = "";
  }

  function updateBot(bot) {
    state.bot = bot || {};
    const online = Boolean(state.bot.online);
    const label = online ? "Bot connected" : "Bot offline";
    const badge = $("connection-badge");
    badge.className = `connection-badge ${online ? "online" : "offline"}`;
    badge.replaceChildren();
    const dot = document.createElement("i");
    dot.className = "status-dot";
    badge.append(dot, document.createTextNode(label));
    const connection = $("bot-connection");
    connection.className = online ? "online" : "offline";
    const smallDot = document.createElement("i");
    smallDot.className = "status-dot";
    connection.replaceChildren(smallDot, document.createTextNode(online ? "Online and ready" : "Waiting for Discord"));
    $("bot-name").textContent = state.bot.name || "SSupport";
    $("preview-bot-name").textContent = state.bot.name || "SSupport";
    setAvatar($("bot-avatar"), state.bot.name, state.bot.avatar_url);
    setAvatar($("preview-avatar"), state.bot.name, state.bot.avatar_url);
    updateActions();
  }

  async function acceptSession(session) {
    state.csrf = session.csrf_token || "";
    state.authenticated = Boolean(session.authenticated);
    updateBot(session.bot);
    $("boot-screen").hidden = true;
    if (!state.authenticated) return showLogin();
    $("login-screen").hidden = true;
    $("workspace").hidden = false;
    await loadGuilds();
  }

  function emptyState(title, description) {
    $("empty-title").textContent = title;
    $("empty-description").textContent = description;
    $("empty-state").hidden = false;
    $("editor-workspace").hidden = true;
    $("save-bar").hidden = true;
    $("test-button").disabled = true;
  }

  async function loadGuilds() {
    if (state.loading || state.saving) return;
    $("retry-button").disabled = true;
    try {
      const payload = await api("/api/guilds");
      state.guilds = payload.guilds || [];
      const picker = $("guild-select");
      picker.replaceChildren();
      if (!state.guilds.length) {
        picker.add(new Option("No servers available", ""));
        picker.disabled = true;
        emptyState(
          "No servers available",
          "Your bot’s servers will appear here once it connects to Discord and joins a server.",
        );
        return;
      }
      for (const guild of state.guilds) picker.add(new Option(guild.name, String(guild.id)));
      picker.disabled = false;
      let stored = "";
      try {
        stored = localStorage.getItem("ssupport.guild") || "";
      } catch (_) {}
      const target = [state.guildId, stored, String(state.guilds[0].id)].find((id) =>
        state.guilds.some((g) => String(g.id) === id),
      );
      picker.value = target;
      if (state.dirty && state.draft && state.guildId === target) {
        $("empty-state").hidden = true;
        $("editor-workspace").hidden = false;
        $("save-bar").hidden = false;
        renderEditor();
      } else {
        await loadGuild(target);
      }
    } catch (error) {
      emptyState("Waiting for your bot", error.message);
      if (error.status !== 401) notice(error.message, "error");
    } finally {
      $("retry-button").disabled = false;
    }
  }

  function eventSettings(settings) {
    return { welcome: clone(settings.welcome), leave: clone(settings.leave) };
  }

  async function loadGuild(guildId) {
    const version = ++state.loadVersion;
    state.loading = true;
    state.guildId = guildId;
    state.data = null;
    state.saved = null;
    state.draft = null;
    state.dirty = false;
    clearNotice();
    emptyState("Loading your settings", "Reading this server’s current configuration…");
    $("empty-state").setAttribute("aria-busy", "true");
    $("guild-select").disabled = true;
    try {
      const payload = await api(`/api/guilds/${encodeURIComponent(guildId)}/settings`);
      if (version !== state.loadVersion) return;
      applyServerSettings(payload);
      try {
        localStorage.setItem("ssupport.guild", guildId);
      } catch (_) {}
      $("empty-state").hidden = true;
      $("editor-workspace").hidden = false;
      $("save-bar").hidden = false;
      renderEditor();
    } catch (error) {
      if (version !== state.loadVersion) return;
      emptyState("Couldn’t load this server", error.message);
      if (error.status !== 401) notice(error.message, "error");
    } finally {
      if (version === state.loadVersion) {
        state.loading = false;
        $("guild-select").disabled = !state.guilds.length;
        $("empty-state").removeAttribute("aria-busy");
        updateActions();
      }
    }
  }

  function applyServerSettings(payload) {
    state.data = payload;
    state.saved = clone(payload.settings);
    state.draft = eventSettings(payload.settings);
    state.dirty = false;
    state.editVersion += 1;
    const guild = payload.guild || {};
    setAvatar($("guild-avatar"), guild.name, guild.icon_url);
    populateDestinations();
    populatePlaceholders();
  }

  function populateDestinations() {
    const channels = $("channel-id");
    channels.replaceChildren(new Option("Choose a channel", ""));
    const groups = new Map();
    for (const channel of state.data.channels || []) {
      const category = channel.category || "Text channels";
      let group = groups.get(category);
      if (!group) {
        group = document.createElement("optgroup");
        group.label = category;
        groups.set(category, group);
        channels.append(group);
      }
      const option = new Option(
        `# ${channel.name}${channel.can_send ? "" : " — missing permissions"}`,
        String(channel.id),
      );
      option.disabled = !channel.can_send;
      group.append(option);
    }
    const roles = $("role-ids");
    roles.replaceChildren();
    for (const role of state.data.roles || []) {
      const option = new Option(`${role.name}${role.assignable ? "" : " — unavailable"}`, String(role.id));
      option.disabled = !role.assignable;
      roles.add(option);
    }
    if (!roles.options.length) {
      const option = new Option("No assignable roles", "");
      option.disabled = true;
      roles.add(option);
    }
  }

  function populatePlaceholders() {
    const chips = $("placeholder-chips"),
      reference = $("placeholder-reference");
    chips.replaceChildren();
    reference.replaceChildren();
    for (const [key, description] of Object.entries(state.data.placeholders || {})) {
      const token = key.startsWith("{") ? key : `{${key}}`;
      const term = document.createElement("dt");
      term.textContent = token;
      const detail = document.createElement("dd");
      detail.textContent = description;
      reference.append(term, detail);
      if (["{avatar}", "{server_icon}", "{user_id}"].includes(token)) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "placeholder-chip";
      button.textContent = token;
      button.title = description;
      button.addEventListener("click", () => insertPlaceholder(token));
      chips.append(button);
    }
  }

  function getField(object, path) {
    return path.split(".").reduce((value, key) => value?.[key], object);
  }
  function setField(object, path, value) {
    const pieces = path.split(".");
    if (pieces.length === 2) object[pieces[0]][pieces[1]] = value;
    else object[path] = value;
  }

  function renderEditor() {
    if (!state.draft) return;
    const current = state.draft[state.event];
    for (const input of fields) {
      const value = getField(current, input.dataset.field);
      if (input.type === "checkbox") input.checked = Boolean(value);
      else if (input.multiple) {
        for (const option of input.options) {
          option.selected = (value || []).includes(option.value);
          const role = state.data.roles.find((item) => String(item.id) === option.value);
          option.disabled = !role?.assignable && !option.selected;
        }
      } else {
        input.value = value ?? "";
      }
    }
    if (current.channel_id && !Array.from($("channel-id").options).some((o) => o.value === current.channel_id)) {
      $("channel-id").add(new Option("Unavailable channel — select a replacement", current.channel_id));
      $("channel-id").value = current.channel_id;
    }
    for (const roleId of state.draft.welcome.role_ids || []) {
      if (!Array.from($("role-ids").options).some((o) => o.value === roleId)) {
        const option = new Option("Deleted role — remove this selection", roleId);
        option.selected = true;
        $("role-ids").add(option);
      }
    }
    $("welcome-options").hidden = state.event !== "welcome";
    $("delivery-subtitle").textContent =
      state.event === "welcome"
        ? "Choose where welcome messages are sent."
        : "Choose where departure messages are sent.";
    $("content").placeholder =
      state.event === "welcome"
        ? "Welcome {user} to **{server}**!"
        : "Goodbye, {user_name}. Thanks for being part of **{server}**.";
    $("preview-tip-text").textContent =
      state.event === "welcome"
        ? "Point new members toward a good first step: read the rules, choose a role, or say hello."
        : "Keep it kind and simple. A short goodbye leaves the door open for a return.";
    document.querySelectorAll("[data-event]").forEach((tab) => {
      const active = tab.dataset.event === state.event;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    $("editor-panel").setAttribute("aria-labelledby", `tab-${state.event}`);
    updateEditorState();
    renderPreview();
    updateActions();
  }

  function updateEditorState() {
    if (!state.draft) return;
    const current = state.draft[state.event];
    $("embed-fields").hidden = !current.embed.enabled;
    $("embed-disabled-hint").hidden = current.embed.enabled;
    const privateOnly = state.event === "welcome" && current.dm_enabled;
    $("channel-required").hidden = privateOnly;
    $("channel-help").textContent = privateOnly
      ? "Optional with private welcomes enabled. Leave empty to send only a DM."
      : "The bot needs permission to view this channel and send messages.";
    const length = current.content.length;
    $("content-count").textContent = `${length.toLocaleString()} / 2,000`;
    $("content-count").classList.toggle("at-limit", length >= 1900);
    if (/^#[a-f0-9]{6}$/i.test(current.embed.color)) $("embed-color-picker").value = current.embed.color;
    for (const event of ["welcome", "leave"])
      $(event + "-state-dot").classList.toggle("enabled", state.draft[event].enabled);
  }

  function updateDirty() {
    state.editVersion += 1;
    state.dirty = JSON.stringify(state.draft) !== JSON.stringify(eventSettings(state.saved));
    updateEditorState();
    renderPreview();
    updateActions();
  }

  function updateActions() {
    const locked = state.saving || state.loading;
    for (const field of fields) {
      const welcomeOnly = ["dm_enabled", "role_ids"].includes(field.dataset.field);
      const embedField = field.dataset.field.startsWith("embed.") && field.dataset.field !== "embed.enabled";
      field.disabled =
        locked ||
        !state.draft ||
        (welcomeOnly && state.event !== "welcome") ||
        (embedField && !state.draft?.[state.event]?.embed.enabled);
    }
    $("embed-color-picker").disabled = locked || !state.draft?.[state.event]?.embed.enabled;
    $("guild-select").disabled = locked || !state.guilds.length;
    document.querySelectorAll("[data-event], .placeholder-chip").forEach((element) => {
      element.disabled = locked;
    });
    $("save-button").disabled = locked || !state.dirty || !state.bot.online;
    $("discard-button").disabled = locked || !state.dirty;
    $("logout").disabled = locked || state.testing;
    const savedEvent = state.saved?.[state.event];
    $("test-button").disabled = locked || state.testing || state.dirty || !state.bot.online || !savedEvent?.channel_id;
    $("test-button").title = state.dirty
      ? "Save your changes before sending a test"
      : !savedEvent?.channel_id
        ? "Choose and save a channel first"
        : "Send the saved message to your selected channel";
    $("save-bar").classList.toggle("dirty", state.dirty);
    $("save-button").querySelector("span").textContent = state.saving ? "Saving…" : "Save changes";
    $("save-status-title").textContent = state.saving
      ? "Saving your changes…"
      : state.dirty
        ? "You have unsaved changes"
        : "All changes saved";
    $("save-status-description").textContent = state.dirty
      ? "Save to apply these settings to your bot."
      : state.bot.online
        ? "Your bot is using these settings."
        : "Saved settings · waiting for your bot to reconnect.";
    $("summary-sync-text").textContent = state.dirty
      ? "Previewing unsaved changes."
      : state.lastSaved
        ? `Saved at ${state.lastSaved.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}. Changes are live.`
        : "Settings load directly from your bot.";
  }

  function readInput(input) {
    if (!state.draft || state.saving) return;
    let value = input.value;
    if (input.type === "checkbox") value = input.checked;
    else if (input.multiple) value = Array.from(input.selectedOptions, (o) => o.value).filter(Boolean);
    else if (input.type === "number") value = input.value === "" ? null : Number(input.value);
    if (input.dataset.field === "channel_id" && !value) value = null;
    setField(state.draft[state.event], input.dataset.field, value);
    updateDirty();
  }

  function insertPlaceholder(token) {
    if (!state.draft || state.saving) return;
    const target = $(state.focusedField) || $("content");
    const input = target.disabled || target.hidden || !target.dataset.field ? $("content") : target;
    const start = input.selectionStart ?? input.value.length,
      end = input.selectionEnd ?? start;
    if (input.maxLength > 0 && input.value.length - (end - start) + token.length > input.maxLength) return;
    input.setRangeText(token, start, end, "end");
    readInput(input);
    input.focus();
  }

  function safeImage(url) {
    if (!url) return "";
    try {
      const parsed = new URL(url, window.location.origin);
      return parsed.protocol === "https:" ? parsed.href : "";
    } catch (_) {
      return "";
    }
  }

  function template(text) {
    const guild = state.data?.guild || {};
    const values = {
      user: "@Alex",
      user_name: "alex",
      display_name: "Alex",
      user_id: "123456789012345678",
      server: guild.name || "your server",
      member_count: Number(guild.member_count || 0).toLocaleString(),
      avatar: "",
      server_icon: guild.icon_url || "",
    };
    return String(text || "").replace(
      /\{(user|user_name|display_name|user_id|server|member_count|avatar|server_icon)\}/g,
      (match, key) => values[key] ?? match,
    );
  }

  function previewText(element, value, markdown = true) {
    const rendered = template(value);
    element.replaceChildren();
    if (!markdown) {
      element.textContent = rendered;
      return;
    }
    const expression = /(\*\*[^*]+\*\*|`[^`]+`|@Alex)/g;
    let cursor = 0;
    for (const match of rendered.matchAll(expression)) {
      element.append(document.createTextNode(rendered.slice(cursor, match.index)));
      const text = match[0];
      const node = document.createElement(text === "@Alex" ? "span" : text.startsWith("**") ? "strong" : "code");
      if (text === "@Alex") {
        node.className = "preview-mention";
        node.textContent = text;
      } else node.textContent = text.slice(text.startsWith("**") ? 2 : 1, text.startsWith("**") ? -2 : -1);
      element.append(node);
      cursor = match.index + text.length;
    }
    element.append(document.createTextNode(rendered.slice(cursor)));
  }

  function renderPreview() {
    if (!state.draft || !state.data) return;
    const current = state.draft[state.event],
      embed = current.embed;
    const channel = (state.data.channels || []).find((item) => String(item.id) === current.channel_id);
    $("preview-channel").textContent = channel?.name || "choose-a-channel";
    previewText($("preview-content"), current.content);
    $("preview-embed").hidden = !embed.enabled;
    $("preview-empty").hidden = Boolean(current.content.trim() || embed.enabled);
    $("preview-embed").style.borderLeftColor = /^#[a-f0-9]{6}$/i.test(embed.color) ? embed.color : "#4f8b78";
    previewText($("preview-embed-title"), embed.title);
    previewText($("preview-embed-description"), embed.description);
    previewText($("preview-embed-author"), embed.author, false);
    previewText($("preview-embed-footer"), embed.footer, false);
    const thumbnail = $("preview-thumbnail");
    thumbnail.hidden = embed.thumbnail === "none";
    setAvatar(
      thumbnail,
      embed.thumbnail === "avatar" ? "Alex" : state.data.guild?.name,
      embed.thumbnail === "server" ? state.data.guild?.icon_url : "",
    );
    const image = safeImage(template(embed.image_url));
    $("preview-image").hidden = !image;
    if (image && $("preview-image").getAttribute("src") !== image) $("preview-image").src = image;
    if (!image) $("preview-image").removeAttribute("src");
    $("summary-status").textContent = current.enabled
      ? state.event === "welcome"
        ? "Ready to welcome"
        : "Ready to say goodbye"
      : "Message disabled";
    $("summary-status").classList.toggle("enabled", current.enabled);
    let description;
    if (!current.enabled) description = "This event is paused. Enable it and save when you’re ready.";
    else if (!channel)
      description =
        state.event === "welcome" && current.dm_enabled
          ? "New members will receive a private welcome if their DMs are open. No public message will be sent."
          : "Choose a channel to finish setting up this message.";
    else
      description = `When a member ${state.event === "welcome" ? "joins" : "leaves"}, ${state.bot.name || "SSupport"} will send this message in #${channel.name}.`;
    if (state.event === "welcome" && current.enabled && current.dm_enabled && channel)
      description += " They’ll also receive a private welcome if their DMs are open.";
    if (current.enabled && current.delete_after) description += ` Removed after ${current.delete_after} seconds.`;
    $("summary-description").textContent = description;
  }

  function validationError() {
    for (const event of ["welcome", "leave"]) {
      const current = state.draft[event],
        label = event === "welcome" ? "Welcome" : "Goodbye";
      if (current.enabled && !current.channel_id && !(event === "welcome" && current.dm_enabled))
        return `${label}: choose a message channel before enabling this event.`;
      if (!Number.isInteger(current.delete_after) || current.delete_after < 0 || current.delete_after > 3600)
        return `${label}: automatic deletion must be a whole number from 0 to 3,600 seconds.`;
      if (!/^#[a-f0-9]{6}$/i.test(current.embed.color)) return `${label}: use a six-digit hex color, such as #4F8B78.`;
      if (!current.content.trim() && !current.embed.enabled) return `${label}: add message text or enable an embed.`;
      if (
        current.embed.enabled &&
        !["title", "description", "author", "footer", "image_url"].some((key) => current.embed[key]?.trim()) &&
        current.embed.thumbnail === "none"
      )
        return `${label}: add some content to your embed.`;
    }
    return "";
  }

  async function saveSettings() {
    if (!state.dirty || state.saving || !state.draft) return;
    const invalid = validationError();
    if (invalid) {
      notice(invalid, "error");
      $("notice").scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    state.saving = true;
    updateActions();
    clearNotice();
    const guildId = state.guildId,
      version = state.loadVersion;
    try {
      const payload = await api(`/api/guilds/${encodeURIComponent(guildId)}/settings`, {
        method: "PUT",
        body: {
          settings: clone(state.draft),
          revision: state.saved.revision,
        },
      });
      if (version !== state.loadVersion || guildId !== state.guildId) return;
      if (!payload.settings?.revision)
        throw new ApiError("The server did not confirm the save. Reload before making further changes.", 500);
      state.saved = clone(payload.settings);
      state.draft = eventSettings(payload.settings);
      state.data.settings = clone(payload.settings);
      state.dirty = false;
      state.editVersion += 1;
      state.lastSaved = new Date();
      renderEditor();
      notice("Changes saved. Your bot will use these settings for the next member event.");
    } catch (error) {
      notice(
        error.status === 409
          ? "These settings changed elsewhere. Your edits are still here. Reload the latest settings before saving again."
          : error.message,
        error.status === 409 ? "warning" : "error",
        error.status === 409,
      );
    } finally {
      state.saving = false;
      updateActions();
    }
  }

  async function sendTest() {
    if (!state.saved || state.dirty || state.testing) return;
    const guildId = state.guildId,
      version = state.loadVersion,
      event = state.event;
    state.testing = true;
    updateActions();
    clearNotice();
    try {
      const payload = await api(`/api/guilds/${encodeURIComponent(guildId)}/test`, { method: "POST", body: { event } });
      if (version !== state.loadVersion || guildId !== state.guildId || event !== state.event) return;
      notice(payload.message || "Test sent to the saved channel. Check Discord to see your message.");
    } catch (error) {
      if (version === state.loadVersion && guildId === state.guildId && event === state.event)
        notice(error.message, "error");
    } finally {
      state.testing = false;
      updateActions();
    }
  }

  async function refresh() {
    if (!state.authenticated || state.loading || state.saving || state.testing || state.refreshing || document.hidden)
      return;
    state.refreshing = true;
    try {
      const session = await api("/api/session");
      if (!state.authenticated) return;
      if (!session.authenticated) {
        showLogin();
        return;
      }
      state.csrf = session.csrf_token || state.csrf;
      updateBot(session.bot);
      if (!state.bot.online || state.dirty || !state.guildId || !state.saved) return;
      const guildId = state.guildId,
        version = state.loadVersion,
        editVersion = state.editVersion;
      const payload = await api(`/api/guilds/${encodeURIComponent(guildId)}/settings`);
      if (
        !state.authenticated ||
        !state.saved ||
        state.dirty ||
        state.saving ||
        version !== state.loadVersion ||
        editVersion !== state.editVersion ||
        guildId !== state.guildId
      )
        return;
      const changed = payload.settings.revision !== state.saved.revision;
      const metadata = (data) =>
        JSON.stringify({
          guild: data.guild,
          channels: data.channels,
          roles: data.roles,
        });
      const metadataChanged = metadata(payload) !== metadata(state.data);
      if (changed || metadataChanged) {
        applyServerSettings(payload);
        renderEditor();
        if (changed) notice("Settings updated from your bot. You’re viewing the latest version.");
      }
    } catch (error) {
      if (state.authenticated && error.status !== 401) {
        updateBot({ ...state.bot, online: false });
        notice(error.message, "warning");
      }
    } finally {
      state.refreshing = false;
    }
  }

  function closeNavigation() {
    $("sidebar").classList.remove("open");
    $("sidebar-backdrop").hidden = true;
    $("mobile-menu").setAttribute("aria-expanded", "false");
  }

  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("login-submit").disabled = true;
    $("login-error").hidden = true;
    try {
      const session = await api("/api/login", {
        method: "POST",
        body: { token: $("access-token").value.trim() },
      });
      $("access-token").value = "";
      await acceptSession(session.authenticated ? session : await api("/api/session"));
    } catch (error) {
      $("login-error").textContent = error.message;
      $("login-error").hidden = false;
    } finally {
      $("login-submit").disabled = false;
    }
  });

  $("logout").addEventListener("click", async () => {
    if (state.dirty && !window.confirm("Discard unsaved changes and sign out?")) return;
    $("logout").disabled = true;
    try {
      await api("/api/logout", { method: "POST", body: {} });
      state.draft = null;
      state.saved = null;
      state.dirty = false;
      state.csrf = "";
      showLogin();
    } catch (error) {
      notice(error.message, "error");
    } finally {
      $("logout").disabled = false;
    }
  });

  $("guild-select").addEventListener("change", async () => {
    const guildId = $("guild-select").value;
    if (state.dirty && !window.confirm("Discard unsaved changes and switch servers?")) {
      $("guild-select").value = state.guildId;
      return;
    }
    closeNavigation();
    await loadGuild(guildId);
  });
  document.querySelectorAll("[data-event]").forEach((tab) => {
    tab.addEventListener("click", () => {
      if (state.saving) return;
      state.event = tab.dataset.event;
      state.focusedField = "content";
      renderEditor();
    });
    tab.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const target =
        event.key === "Home"
          ? "welcome"
          : event.key === "End"
            ? "leave"
            : state.event === "welcome"
              ? "leave"
              : "welcome";
      $("tab-" + target).click();
      $("tab-" + target).focus();
    });
  });
  for (const input of fields) {
    input.addEventListener(input.tagName === "SELECT" || input.type === "checkbox" ? "change" : "input", () =>
      readInput(input),
    );
    if (
      ["content", "embed.title", "embed.description", "embed.author", "embed.footer", "embed.image_url"].includes(
        input.dataset.field,
      )
    )
      input.addEventListener("focus", () => {
        state.focusedField = input.id;
      });
  }
  $("embed-color-picker").addEventListener("input", () => {
    $("embed-color").value = $("embed-color-picker").value;
    readInput($("embed-color"));
  });
  $("editor-panel").addEventListener("submit", (event) => {
    event.preventDefault();
    saveSettings();
  });
  $("save-button").addEventListener("click", saveSettings);
  $("discard-button").addEventListener("click", () => {
    state.draft = eventSettings(state.saved);
    state.dirty = false;
    state.editVersion += 1;
    clearNotice();
    renderEditor();
  });
  $("test-button").addEventListener("click", sendTest);
  $("notice-dismiss").addEventListener("click", clearNotice);
  $("notice-reload").addEventListener("click", () => {
    if (!state.dirty || window.confirm("Discard your edits and reload the latest saved settings?"))
      loadGuild(state.guildId);
  });
  $("retry-button").addEventListener("click", loadGuilds);
  $("preview-image").addEventListener("error", () => {
    $("preview-image").hidden = true;
  });
  $("mobile-menu").addEventListener("click", () => {
    const open = !$("sidebar").classList.contains("open");
    $("sidebar").classList.toggle("open", open);
    $("sidebar-backdrop").hidden = !open;
    $("mobile-menu").setAttribute("aria-expanded", String(open));
  });
  $("sidebar-backdrop").addEventListener("click", closeNavigation);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeNavigation();
  });
  window.addEventListener("beforeunload", (event) => {
    if (state.dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.setInterval(refresh, 10000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
  api("/api/session")
    .then(acceptSession)
    .catch((error) => {
      showLogin();
      $("login-error").textContent = error.message;
      $("login-error").hidden = false;
    });
})();
