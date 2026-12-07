"use strict";

(() => {
  const themeKey = "ssupport.theme";
  const mediaTheme = window.matchMedia("(prefers-color-scheme: dark)");
  let theme = "system";
  try {
    const savedTheme = localStorage.getItem(themeKey);
    if (["light", "dark", "system"].includes(savedTheme)) theme = savedTheme;
  } catch (_) {}
  function applyTheme() {
    document.documentElement.dataset.theme =
      theme === "system" ? (mediaTheme.matches ? "dark" : "light") : theme;
  }
  applyTheme();
  mediaTheme.addEventListener("change", applyTheme);

  document.addEventListener("DOMContentLoaded", () => {
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    document.querySelectorAll("[data-theme-select]").forEach((select) => {
      select.value = theme;
      select.addEventListener("change", () => {
        theme = select.value;
        document.documentElement.classList.add("theme-changing");
        applyTheme();
        try {
          localStorage.setItem(themeKey, theme);
        } catch (_) {}
        document.querySelectorAll("[data-theme-select]").forEach((picker) => {
          picker.value = theme;
        });
        setTimeout(
          () => document.documentElement.classList.remove("theme-changing"),
          220,
        );
      });
    });
    if ("IntersectionObserver" in window && !reducedMotion.matches) {
      const observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries)
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              observer.unobserve(entry.target);
            }
        },
        { threshold: 0.12 },
      );
      document.querySelectorAll(".reveal").forEach((element) => {
        element.classList.add("will-reveal");
        observer.observe(element);
      });
    }
    if (!document.getElementById("workspace")) return;
    const $ = (id) => document.getElementById(id);
    const clone = (value) => JSON.parse(JSON.stringify(value));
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
    const icon = (name, extra = "") =>
      `<svg class="icon ${extra}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
    const get = (object, path) =>
      path.split(".").reduce((value, key) => value?.[key], object);
    const set = (object, path, value) => {
      const keys = path.split(".");
      const last = keys.pop();
      const target = keys.reduce((result, key) => result[key], object);
      target[last] = value;
    };
    const pages = {
      overview: {
        title: "Overview",
        eyebrow: "SERVER MANAGEMENT",
        description:
          "Review your configuration and manage the tools your community uses.",
        icon: "grid",
        group: "WORKSPACE",
      },
      setup: {
        title: "Security setup",
        eyebrow: "SERVER PROTECTION",
        description:
          "Set up protection roles, check permissions, and review members who need attention.",
        icon: "settings",
        group: "SECURITY",
        module: "security",
      },
      antinuke: {
        title: "Anti-Nuke",
        eyebrow: "SERVER PROTECTION",
        description:
          "Stop destructive actions before they become a bigger problem.",
        icon: "shield",
        module: "security",
      },
      antiraid: {
        title: "Anti-Raid",
        eyebrow: "SERVER PROTECTION",
        description:
          "Control join surges, suspicious accounts, and active raid holds.",
        icon: "users",
        module: "security",
      },
      automod: {
        title: "Auto moderation",
        eyebrow: "SERVER PROTECTION",
        description:
          "Set clear limits for messages, mentions, links, and attachments.",
        icon: "filter",
        module: "security",
      },
      verification: {
        title: "Verification",
        eyebrow: "SERVER PROTECTION",
        description:
          "Give real members a simple way in. Keep unverified accounts contained.",
        icon: "check",
        module: "security",
      },
      trust: {
        title: "Trust & exemptions",
        eyebrow: "SERVER PROTECTION",
        description:
          "Choose who can bypass protection and where moderation rules apply.",
        icon: "key",
        module: "security",
      },
      welcome: {
        title: "Welcome & goodbye",
        eyebrow: "MEMBER EXPERIENCE",
        description: "Customize member messages, automatic roles, and embeds.",
        icon: "wave",
        group: "COMMUNITY",
        module: "welcome",
      },
      tickets: {
        title: "Tickets",
        eyebrow: "COMMUNITY SUPPORT",
        description:
          "Create support panels and keep every ticket flowing to the right people.",
        icon: "ticket",
        module: "tickets",
      },
      webhooks: {
        title: "Webhooks",
        eyebrow: "MESSAGE COMPOSER",
        description:
          "Create custom messages and embeds, preview them, and send with your own webhook.",
        icon: "send",
      },
      economy: {
        title: "Economy",
        eyebrow: "COMMUNITY ENGAGEMENT",
        description:
          "Balance rewards, cooldowns, and spending limits for your community.",
        icon: "coins",
        module: "general",
      },
      general: {
        title: "General",
        eyebrow: "BOT CONFIGURATION",
        description:
          "The everyday details: commands, bot presence, and message counting.",
        icon: "settings",
        group: "CONFIGURATION",
        module: "general",
      },
    };
    const navigationOrder = [
      "overview",
      "welcome",
      "tickets",
      "webhooks",
      "economy",
      "setup",
      "antinuke",
      "antiraid",
      "automod",
      "verification",
      "trust",
      "general",
    ];
    const field = (path, label, type = "text", help = "", options = {}) => ({
      path,
      label,
      type,
      help,
      ...options,
    });
    const number = (path, label, min, max, help = "") =>
      field(path, label, "number", help, { min, max });
    const securitySections = {
      setup: [
        {
          title: "Server protection",
          description:
            "Setup creates a quarantine role and log channel automatically. These overrides are optional.",
          fields: [
            field(
              "enabled",
              "Enable server protection",
              "toggle",
              "Master switch for Anti-Nuke, Anti-Raid, auto moderation, and verification.",
            ),
            field(
              "log_channel",
              "Security log channel",
              "channel",
              "Setup creates a private log channel if none is configured. You can choose a different destination later.",
            ),
            field(
              "quarantine_role",
              "Quarantine role",
              "role",
              "Setup creates this role for you. Select an existing safe role only if you want an override.",
            ),
          ],
        },
      ],
      antinuke: [
        {
          title: "Protection controls",
          description:
            "Monitor administrative actions and respond to destructive activity.",
          fields: [
            field(
              "antinuke",
              "Enable Anti-Nuke",
              "toggle",
              "Monitor destructive administrative actions in the audit log.",
            ),
          ],
        },
        {
          title: "Detection & response",
          fields: [
            number(
              "nuke_limit",
              "Action threshold",
              1,
              20,
              "Actions by one actor before a response is triggered.",
            ),
            number(
              "nuke_window",
              "Detection window (seconds)",
              3,
              120,
              "Count actions within this rolling window.",
            ),
            field(
              "nuke_action",
              "Response",
              "select",
              "Quarantine removes manageable roles. Kick and ban remove the actor.",
              {
                choices: [
                  ["quarantine", "Quarantine"],
                  ["kick", "Kick from server"],
                  ["ban", "Ban from server"],
                ],
              },
            ),
            field(
              "block_bots",
              "Block untrusted bots",
              "toggle",
              "Respond to untrusted bot additions; also applies to Anti-Raid join checks.",
            ),
            field(
              "block_webhooks",
              "Block untrusted webhooks",
              "toggle",
              "Treat webhook creation by an untrusted actor as an immediate threat.",
            ),
          ],
        },
      ],
      antiraid: [
        {
          title: "Join protection",
          fields: [
            field(
              "antiraid",
              "Enable Anti-Raid",
              "toggle",
              "Watch for join surges and suspicious new accounts.",
            ),
            number(
              "raid_joins",
              "Join threshold",
              2,
              100,
              "Number of joins needed to trigger a raid hold.",
            ),
            number(
              "raid_window",
              "Join window (seconds)",
              3,
              120,
              "Count arriving members within this rolling window.",
            ),
            number(
              "raid_cooldown",
              "Raid hold duration (seconds)",
              30,
              3600,
              "Quarantine new arrivals for this long after detecting a raid.",
            ),
            number(
              "min_account_age_hours",
              "Minimum account age (hours)",
              0,
              8760,
              "Quarantine accounts younger than this. Set to 0 to allow any age.",
            ),
          ],
        },
      ],
      automod: [
        {
          title: "Message moderation",
          fields: [
            field(
              "automod",
              "Enable auto moderation",
              "toggle",
              "Detect spam and filter messages from members who are not exempt.",
            ),
            number(
              "spam_messages",
              "Message threshold",
              3,
              30,
              "Maximum messages in the spam detection window.",
            ),
            number("spam_window", "Spam window (seconds)", 2, 60),
            number("duplicate_messages", "Repeated message threshold", 2, 20),
            number(
              "mention_limit",
              "Mention limit",
              2,
              50,
              "How many mentions trigger a violation.",
            ),
            number(
              "attachment_limit",
              "Attachment limit per message",
              1,
              10,
              "How many attachments a member can include before auto moderation responds.",
            ),
            number(
              "timeout_minutes",
              "Timeout duration (minutes)",
              1,
              40320,
              "How long members are timed out after a moderation violation.",
            ),
          ],
        },
        {
          title: "Content filters",
          fields: [
            field(
              "block_invites",
              "Block Discord invites",
              "toggle",
              "Remove invite links in channels where moderation applies.",
            ),
            field(
              "block_links",
              "Block external links",
              "toggle",
              "Remove external links from messages.",
            ),
            field(
              "blocked_words",
              "Blocked words & phrases",
              "list",
              "One entry per line. Up to 100 entries.",
            ),
            field(
              "blocked_extensions",
              "Blocked attachment extensions",
              "list",
              "One extension per line, including the dot. For example: .exe or .bat.",
            ),
          ],
        },
      ],
      verification: [
        {
          title: "Member verification (optional)",
          description:
            "Base protection works without verification. Enable this module only if you want new members to pass a challenge.",
          fields: [
            field(
              "verification",
              "Require member verification",
              "toggle",
              "Optional opt-in. Leave this off to protect your server without requiring a join challenge.",
            ),
            field(
              "verification_channel",
              "Verification channel",
              "channel",
              "Leave blank to create a verification channel automatically, or choose an existing channel. Setup creates any missing verification roles and enables this optional module.",
              { emptyLabel: "Create a verification channel automatically" },
            ),
            field(
              "unverified_role",
              "Unverified role",
              "role",
              "Created automatically when you post a verification panel. No manual role selection is needed.",
            ),
            field(
              "verified_role",
              "Verified role",
              "role",
              "Created automatically for successful verification. You can override it with an existing safe role.",
            ),
            number(
              "verification_timeout_minutes",
              "Verification deadline (minutes)",
              1,
              1440,
              "Quarantine members who do not verify before this deadline.",
            ),
          ],
        },
      ],
      trust: [
        {
          title: "Trusted people & roles",
          description: "Trust grants a security bypass. Keep this list short.",
          fields: [
            field(
              "trusted_users",
              "Trusted user IDs",
              "list",
              "One Discord user ID per line. Up to 100. IDs remain exact, even for large snowflakes.",
            ),
            field(
              "trusted_roles",
              "Trusted roles",
              "roles",
              "Members with one of these roles bypass security checks.",
            ),
          ],
        },
        {
          title: "Auto moderation exemptions",
          fields: [
            field(
              "exempt_channels",
              "Exempt channels",
              "channels",
              "Auto moderation skips messages in these channels.",
            ),
            field(
              "exempt_roles",
              "Exempt roles",
              "roles",
              "Members with one of these roles bypass auto moderation.",
            ),
          ],
        },
      ],
    };
    const generalSections = {
      general: [
        {
          title: "Commands & presence",
          fields: [
            field(
              "general.command_prefix",
              "Command prefix",
              "text",
              "Prefix for message commands in this server. Slash commands are always available.",
              { maxLength: 16, required: true },
            ),
            field(
              "general.activity",
              "Bot activity",
              "text",
              "Bot owner only. This presence is shared across every connected server. Leave blank to clear.",
              { maxLength: 128 },
            ),
          ],
        },
        {
          title: "Message counting",
          fields: [
            field(
              "messages.enabled",
              "Count member messages",
              "toggle",
              "Track new messages from human members in this server.",
            ),
            field(
              "messages.ignored_channels",
              "Ignored channels",
              "channels",
              "Do not count messages sent to these channels.",
            ),
            field(
              "messages.ignored_roles",
              "Ignored roles",
              "roles",
              "Do not count messages from members with any of these roles.",
            ),
          ],
        },
      ],
      economy: [
        {
          title: "Economy controls",
          fields: [
            field(
              "economy.enabled",
              "Enable economy",
              "toggle",
              "Allow members to use economy commands in this server.",
            ),
            number(
              "economy.starting_balance",
              "Starting balance (coins)",
              0,
              1000000000,
              "Applied when a new account is created; existing balances stay the same.",
            ),
            number(
              "economy.max_amount",
              "Transaction limit (coins)",
              1,
              1000000,
              "Maximum amount for transfers, deposits, withdrawals, and work rewards.",
            ),
          ],
        },
        {
          title: "Daily rewards",
          fields: [
            number("economy.daily_reward", "Daily reward (coins)", 1, 1000000),
            number(
              "economy.daily_cooldown",
              "Daily cooldown (seconds)",
              1,
              2592000,
              "86,400 seconds equals 24 hours.",
            ),
            number(
              "economy.daily_streak_bonus",
              "Streak bonus (coins per day)",
              0,
              1000000,
            ),
            number(
              "economy.daily_streak_max",
              "Maximum streak multiplier (days)",
              1,
              365,
              "Limits how many streak days increase the daily reward.",
            ),
          ],
        },
        {
          title: "Work rewards",
          fields: [
            number(
              "economy.work_reward_min",
              "Minimum work reward (coins)",
              1,
              1000000,
            ),
            number(
              "economy.work_reward_max",
              "Maximum work reward (coins)",
              1,
              1000000,
              "Must be at least the minimum, and no higher than the transaction limit.",
            ),
            number(
              "economy.work_cooldown",
              "Work cooldown (seconds)",
              1,
              2592000,
              "3,600 seconds equals 1 hour.",
            ),
          ],
        },
      ],
    };
    const state = {
      authenticated: false,
      csrf: "",
      bot: {},
      guilds: [],
      guildId:
        new URLSearchParams(window.location.search).get("guild_id") || "",
      metadata: null,
      modules: {},
      page: "overview",
      event: "welcome",
      loading: false,
      saving: false,
      action: false,
      refreshing: false,
      generation: 0,
      focusedField: "",
      theme,
      openTickets: new Set(),
      posts: {},
      recovery: {
        kind: "quarantine",
        page: 1,
        members: [],
        loaded: false,
        loading: false,
        has_more: false,
        total: 0,
        error: "",
      },
      transcripts: { items: [], loaded: false, loading: false, error: "" },
    };
    const webhooks = window.SSupportWebhooks({
      api,
      context: () => ({
        guildId: state.guildId,
        page: state.page,
        online: state.bot.online,
        busy: busy(),
      }),
      escape,
      notice: showNotice,
      performAction,
      refreshActions: updateActions,
    });
    const modulePaths = {
      welcome: "settings",
      security: "security",
      tickets: "tickets",
      general: "general",
    };
    const moduleLabels = {
      welcome: "welcome and goodbye",
      security: "all security",
      tickets: "ticket panel",
      general: "general and economy",
    };

    function endpoint(module) {
      return `/api/guilds/${encodeURIComponent(state.guildId)}/${modulePaths[module]}`;
    }
    function isDirty(module) {
      const data = state.modules[module];
      return Boolean(
        data?.draft &&
        JSON.stringify(data.draft) !== JSON.stringify(data.saved),
      );
    }
    function anyDirty() {
      return webhooks.isDirty() || Object.keys(state.modules).some(isDirty);
    }
    function busy() {
      return state.loading || state.saving || state.action;
    }
    function draft(module) {
      return state.modules[module]?.draft;
    }
    function showNotice(message, kind = "success", reload = false) {
      $("notice-text").textContent = message;
      $("notice").className = `notice ${kind}`;
      $("notice-reload").hidden = !reload;
      $("notice").hidden = false;
    }
    function clearNotice() {
      $("notice").hidden = true;
    }
    async function api(path, options = {}) {
      const controller = new AbortController();
      const timeout = setTimeout(
        () => controller.abort(),
        options.timeout ||
          (options.method && options.method !== "GET" ? 135000 : 45000),
      );
      try {
        const response = await fetch(path, {
          method: options.method || "GET",
          credentials: "same-origin",
          cache: "no-store",
          signal: controller.signal,
          headers: {
            Accept: "application/json",
            ...(options.body !== undefined
              ? { "Content-Type": "application/json" }
              : {}),
            ...(state.csrf ? { "X-CSRF-Token": state.csrf } : {}),
          },
          ...(options.body !== undefined
            ? { body: JSON.stringify(options.body) }
            : {}),
        });
        const payload = await response.json().catch(() => ({
          error: "The dashboard returned an unexpected response.",
        }));
        if (!response.ok) {
          if (response.status === 401) showLogin();
          if (
            response.status === 403 &&
            path !== "/api/logout" &&
            !path.includes("/webhooks")
          )
            window.location.assign("/servers");
          const error = new Error(
            payload.error || "The request could not be completed.",
          );
          error.status = response.status;
          throw error;
        }
        return payload;
      } catch (error) {
        if (error.name === "AbortError")
          throw new Error(
            "The bot did not respond in time. Your edits are still here. Check Discord before retrying an action.",
          );
        if (error instanceof TypeError)
          throw new Error(
            "Could not reach the dashboard. Check that the bot is running and try again.",
          );
        throw error;
      } finally {
        clearTimeout(timeout);
      }
    }
    function safeImage(url) {
      try {
        const parsed = new URL(url);
        return parsed.protocol === "https:" ? parsed.href : "";
      } catch (_) {
        return "";
      }
    }
    function avatar(id, name, url) {
      const target = $(id);
      if (!target) return;
      const safe = safeImage(url);
      target.textContent = safe
        ? ""
        : (name || "S").trim().slice(0, 1).toUpperCase();
      target.style.backgroundImage = safe
        ? `url("${safe.replaceAll('"', "%22")}")`
        : "none";
    }
    function updateBot(bot) {
      state.bot = bot || {};
      const online = Boolean(state.bot.online);
      $("connection-badge").className = `badge ${online ? "good" : "warning"}`;
      $("connection-badge").innerHTML =
        `<i class="status-dot"></i>${online ? "Bot connected" : "Bot offline"}`;
      $("bot-name").textContent = state.bot.name || "SSupport";
      $("bot-status").innerHTML =
        `<i class="status-dot"></i>${online ? "Online and ready" : "Waiting for Discord"}`;
      avatar("bot-avatar", state.bot.name, state.bot.avatar_url);
      updateActions();
    }
    function updateUser(user) {
      state.user = user || {};
      $("user-name").textContent =
        user?.display_name || user?.username || "Discord account";
      $("user-handle").textContent = user?.username
        ? `@${user.username}`
        : "Signed in with Discord";
      avatar(
        "user-avatar",
        user?.display_name || user?.username || "?",
        user?.avatar_url,
      );
    }
    function showLogin(
      message = "Your Discord session has expired. Sign in again to continue.",
    ) {
      state.authenticated = false;
      state.loading = false;
      state.saving = false;
      state.action = false;
      state.csrf = "";
      webhooks.reset();
      state.generation += 1;
      $("boot-screen").hidden = true;
      $("workspace").hidden = true;
      $("login-screen").hidden = false;
      $("login-description").textContent = message;
      closeNavigation();
    }
    async function acceptSession(session) {
      state.authenticated = Boolean(session.authenticated);
      state.csrf = session.csrf_token || "";
      state.canManageBot = session.can_manage_bot === true;
      updateBot(session.bot);
      updateUser(session.user);
      $("boot-screen").hidden = true;
      if (!state.authenticated)
        return showLogin(
          "Sign in with Discord to manage your server settings.",
        );
      $("login-screen").hidden = true;
      $("workspace").hidden = false;
      await loadGuilds();
    }
    function storeModule(module, payload) {
      const value = module === "tickets" ? payload.panels : payload.settings;
      if (!value || !(payload.revision || payload.settings?.revision))
        throw new Error(
          `The server did not return complete ${moduleLabels[module]} settings.`,
        );
      const settings = clone(value);
      delete settings.revision;
      state.modules[module] = {
        saved: clone(settings),
        draft: settings,
        revision: payload.revision || payload.settings.revision,
        status: payload.status || {},
        error: "",
      };
    }
    async function loadGuilds() {
      if (busy()) return;
      state.loading = true;
      updateActions();
      try {
        const result = await api("/api/guilds");
        if (!state.authenticated) return;
        state.guilds = result.guilds || [];
        $("guild-select").replaceChildren();
        for (const guild of state.guilds)
          $("guild-select").add(new Option(guild.name, String(guild.id)));
        if (!state.guilds.length) {
          $("guild-select").add(new Option("No servers available", ""));
          window.location.replace("/servers");
          return;
        }
        const guildId = state.guildId;
        if (
          !guildId ||
          !state.guilds.some((guild) => String(guild.id) === guildId)
        ) {
          window.location.replace("/servers");
          return;
        }
        state.loading = false;
        await loadGuild(guildId);
      } catch (error) {
        if (state.authenticated)
          showEmpty("Your bot is unavailable", error.message);
      } finally {
        state.loading = false;
        updateActions();
      }
    }
    function showEmpty(title, description) {
      $("empty-title").textContent = title;
      $("empty-description").textContent = description;
      $("empty-state").hidden = false;
      $("loading-state").hidden = true;
      $("page-content").replaceChildren();
      $("save-bar").hidden = true;
    }
    async function loadGuild(guildId) {
      if (busy()) return;
      const generation = ++state.generation;
      state.guildId = guildId;
      const selectionUrl = new URL(window.location.href);
      selectionUrl.searchParams.set("guild_id", guildId);
      window.history.replaceState(null, "", selectionUrl);
      state.loading = true;
      state.metadata = null;
      state.modules = {};
      webhooks.reset();
      state.posts = {};
      state.openTickets.clear();
      state.recovery = {
        kind: "quarantine",
        page: 1,
        members: [],
        loaded: false,
        loading: false,
        has_more: false,
        total: 0,
        error: "",
      };
      state.transcripts = {
        items: [],
        loaded: false,
        loading: false,
        error: "",
      };
      $("guild-select").value = guildId;
      $("empty-state").hidden = true;
      $("page-content").replaceChildren();
      $("loading-state").hidden = false;
      clearNotice();
      updateActions();
      try {
        const modules = Object.keys(modulePaths);
        const results = await Promise.allSettled(
          modules.map((module) => api(endpoint(module))),
        );
        if (generation !== state.generation || !state.authenticated) return;
        for (const [index, result] of results.entries()) {
          const module = modules[index];
          if (result.status === "fulfilled") {
            try {
              storeModule(module, result.value);
            } catch (error) {
              state.modules[module] = { error: error.message };
            }
            if (module === "welcome") state.metadata = result.value;
          } else state.modules[module] = { error: result.reason.message };
        }
        if (!state.metadata) {
          showEmpty("Could not load this server", state.modules.welcome.error);
          return;
        }
        avatar(
          "guild-avatar",
          state.metadata.guild.name,
          state.metadata.guild.icon_url,
        );
        render();
      } finally {
        if (generation === state.generation) {
          state.loading = false;
          $("loading-state").hidden = true;
          updateActions();
        }
      }
    }
    function navigation() {
      $("navigation").innerHTML = navigationOrder
        .map((key) => [key, pages[key]])
        .map(
          ([key, page]) =>
            `${page.group ? `<div class="nav-group">${page.group}</div>` : ""}<button class="nav-item${state.page === key ? " active" : ""}" data-page="${key}"${state.page === key ? ' aria-current="page"' : ""}>${icon(page.icon)}<span>${page.title}</span>${page.module && isDirty(page.module) ? '<i class="nav-dot" aria-label="Unsaved changes"></i>' : ""}</button>`,
        )
        .join("");
    }
    function optionsFor(type, selected = [], assignableOnly = false) {
      const source = type.includes("role")
        ? state.metadata?.roles
        : type.includes("categor")
          ? state.metadata?.categories
          : state.metadata?.channels;
      const values = (source || []).map((item) => ({
        id: String(item.id),
        label: `${type.includes("channel") ? "#" : ""}${item.name}`,
        disabled: Boolean(assignableOnly && !item.assignable),
      }));
      for (const value of selected.filter(Boolean))
        if (!values.some((item) => item.id === String(value)))
          values.push({
            id: String(value),
            label: `Unavailable \u00b7 ${value}`,
            disabled: false,
          });
      return values;
    }
    function inputField(module, spec, value) {
      const id = `input-${module}-${spec.path.replaceAll(".", "-")}`;
      const hintId = `${id}-hint`;
      const attributes = `id="${id}" data-module="${module}" data-path="${spec.path}" ${spec.help ? `aria-describedby="${hintId}"` : ""}`;
      const label = `<label id="${id}-label" for="${id}">${escape(spec.label)}</label>`;
      const help = spec.help
        ? `<p class="field-help" id="${hintId}">${escape(spec.help)}</p>`
        : "";
      const wrapper = `id="field-${module}-${spec.path.replaceAll(".", "-")}"`;
      if (spec.type === "toggle")
        return `<div class="field toggle-field" ${wrapper}><div class="toggle-copy">${label}${help}</div><span class="switch"><input ${attributes} type="checkbox" role="switch"${value ? " checked" : ""}/><span class="switch-track"></span></span></div>`;
      let input;
      if (["roles", "channels"].includes(spec.type)) {
        const selected = Array.isArray(value) ? value.map(String) : [];
        const choices = optionsFor(spec.type, selected, spec.assignable);
        input = `<details class="multi-select"><summary id="${id}" aria-labelledby="${id}-label ${id}-value"${spec.help ? ` aria-describedby="${hintId}"` : ""}><span id="${id}-value" data-selection-label>${selected.length ? `${selected.length} selected` : `Choose ${spec.type}\u2026`}</span></summary><div class="multi-options"><input type="search" data-filter-options placeholder="Filter ${spec.type}\u2026" aria-label="Filter ${escape(spec.label)}"/><div class="multi-list">${choices.map((choice) => `<label class="multi-option"><input type="checkbox" data-module="${module}" data-path="${spec.path}" data-option="${escape(choice.id)}"${selected.includes(choice.id) ? " checked" : ""}${choice.disabled && !selected.includes(choice.id) ? " disabled data-unassignable" : ""}/><span>${escape(choice.label)}${choice.disabled ? " (not assignable)" : ""}</span></label>`).join("") || '<p class="multi-none">No options available in this server.</p>'}</div></div></details>`;
      } else if (
        ["select", "role", "channel", "category"].includes(spec.type)
      ) {
        const choices = spec.choices || [
          ["", spec.emptyLabel || `Choose a ${spec.type}\u2026`],
          ...optionsFor(spec.type, [value]).map((choice) => [
            choice.id,
            choice.label,
          ]),
        ];
        input = `<select ${attributes} data-nullable="${spec.type !== "select"}">${choices.map(([key, title]) => `<option value="${escape(key)}"${String(value ?? "") === String(key) ? " selected" : ""}>${escape(title)}</option>`).join("")}</select>`;
      } else if (["textarea", "list"].includes(spec.type)) {
        input = `<textarea ${attributes} rows="${spec.rows || (spec.type === "list" ? 4 : 3)}"${spec.type === "list" ? ' data-list="true"' : ""}${spec.maxLength ? ` maxlength="${spec.maxLength}"` : ""} placeholder="${escape(spec.placeholder || "")}">${escape(spec.type === "list" ? (value || []).join("\n") : value)}</textarea>`;
      } else {
        input = `<input ${attributes} type="${spec.type === "number" ? "number" : "text"}" value="${escape(value)}"${spec.type === "number" ? ` min="${spec.min}" max="${spec.max}" step="1" inputmode="numeric"` : ""}${spec.maxLength ? ` maxlength="${spec.maxLength}"` : ""}${spec.required ? " required" : ""}${spec.color ? ' pattern="#[0-9a-fA-F]{6}"' : ""}/>`;
        if (spec.color || spec.path.endsWith(".color")) {
          const hex =
            spec.type === "number"
              ? `#${Number(value || 0)
                  .toString(16)
                  .padStart(6, "0")}`
              : /^#[a-f0-9]{6}$/i.test(value)
                ? value
                : "#5865f2";
          input = `<div class="color-input"><input type="color" value="${escape(hex)}" data-color-for="${id}" data-color-format="${spec.type === "number" ? "integer" : "hex"}" aria-label="Choose ${escape(spec.label.toLowerCase())}"/>${input}</div>`;
        }
      }
      return `<div class="field setting-field${spec.type === "number" ? " numeric" : ""}" ${wrapper}><div class="field-copy">${label}${help}</div><div class="field-control">${input}</div></div>`;
    }
    function panel(module, section) {
      return `<section class="panel"><div class="panel-header"><div><h2>${escape(section.title)}</h2>${section.description ? `<p>${escape(section.description)}</p>` : ""}</div></div><div class="panel-body">${section.fields.map((spec) => inputField(module, spec, get(draft(module), spec.path))).join("")}${section.extra || ""}</div>${section.footer ? `<div class="panel-footer">${section.footer}</div>` : ""}</section>`;
    }
    function note(title, text, symbol = "info") {
      return `<div class="aside-note">${icon(symbol)}<h3>${escape(title)}</h3><p>${escape(text)}</p></div>`;
    }
    function badge(label, type = "off") {
      return `<span class="badge ${type}"><i class="status-dot"></i>${escape(label)}</span>`;
    }
    function unavailable(module) {
      return `<section class="panel empty-tickets">${icon("info")}<h2>This module is unavailable</h2><p>${escape(state.modules[module]?.error || "The bot could not load these settings.")}</p><button class="button secondary" data-action="reload-module" data-module="${module}">Try again</button></section>`;
    }
    function renderOverview() {
      const guild = state.metadata.guild;
      const security = draft("security");
      const general = draft("general");
      const welcome = draft("welcome");
      const tickets = draft("tickets");
      const protections = security
        ? ["antinuke", "antiraid", "automod", "verification"].filter(
            (key) => security.enabled && security[key],
          ).length
        : "\u2014";
      const stats = [
        [
          "Members",
          Number(guild.member_count || 0).toLocaleString(),
          "People in your community",
          "users",
        ],
        [
          "Active protections",
          `${protections}${security ? " / 4" : ""}`,
          security?.enabled
            ? "Security is monitoring your server"
            : "Server protection is paused",
          "shield",
        ],
        [
          "Ticket panels",
          tickets ? tickets.length : "\u2014",
          "Configured support entry points",
          "ticket",
        ],
        [
          "Message channels",
          (state.metadata.channels || []).length,
          "Text channels available to the bot",
          "grid",
        ],
      ];
      const modules = [
        [
          "antinuke",
          "Administrative action monitoring",
          security && security.enabled && security.antinuke,
        ],
        [
          "antiraid",
          "Join surges and suspicious accounts",
          security && security.enabled && security.antiraid,
        ],
        [
          "automod",
          "Message, mention, and content filters",
          security && security.enabled && security.automod,
        ],
        [
          "verification",
          "A secure first step for new arrivals",
          security && security.enabled && security.verification,
        ],
        [
          "welcome",
          "Arrival messages, roles, and goodbyes",
          welcome && (welcome.welcome.enabled || welcome.leave.enabled),
        ],
        [
          "tickets",
          "Private conversations with your support team",
          tickets && tickets.length > 0,
        ],
        ["webhooks", "Custom messages and embeds for your channels", true],
        [
          "economy",
          "Rewards and a healthy server economy",
          general?.economy.enabled,
        ],
      ];
      const ready = Boolean(state.modules.security?.status.setup_ready);
      const groups = [
        ["Community", "Member experience and support", modules.slice(4)],
        ["Security", "Protection and access control", modules.slice(0, 4)],
      ];
      const steps = [
        [
          "Set up protection",
          "Quarantine, logging, and permission checks",
          ready,
          "setup",
        ],
        [
          "Welcome your members",
          "Messages and automatic member roles",
          Boolean(welcome?.welcome.enabled),
          "welcome",
        ],
        [
          "Create a ticket panel",
          "A private channel for member support",
          Boolean(tickets?.length),
          "tickets",
        ],
      ];
      const dirty = Object.keys(state.modules).filter(isDirty);
      return `${dirty.length ? `<div class="master-banner">${icon("info")}<span>Unsaved ${dirty.map((module) => escape(moduleLabels[module])).join(", ")} settings. Your drafts stay here as you navigate.</span></div>` : ""}
        <section class="overview-welcome">
          <span class="overview-server-mark">${icon("shield")}</span>
          <div class="overview-server-copy"><span class="overview-caption">SERVER WORKSPACE</span><h2>${escape(guild.name)}</h2><p>${ready ? "Protection resources are configured. Review individual modules below." : "Finish security setup to prepare quarantine, logging, and permissions."}</p></div>
          <button class="button ${ready ? "secondary" : "primary"}" data-page="setup">${ready ? "Review security" : "Set up security"}${icon("arrow")}</button>
        </section>
        <div class="stats-grid">${stats.map(([label, value, detail, symbol]) => `<div class="stat"><div class="stat-label">${label}${icon(symbol)}</div><strong class="stat-value">${value}</strong><div class="stat-detail">${detail}</div></div>`).join("")}</div>
        <div class="section-heading"><h2>Server modules</h2><span>Open a module to configure its settings</span></div>
        <div class="overview-grid">${groups.map(([title, description, entries]) => `<section class="panel module-group"><div class="panel-header"><div><h2>${title}</h2><p>${description}</p></div><span class="module-count">${entries.length} modules</span></div>${entries.map(([key, detail, enabled]) => `<button class="module-row" data-page="${key}"><span class="module-icon">${icon(pages[key].icon)}</span><span class="module-copy"><strong>${pages[key].title}</strong><small>${detail}</small></span>${badge(enabled === undefined || enabled === null ? "Unavailable" : key === "webhooks" ? "Available" : enabled ? "Enabled" : "Disabled", enabled ? "good" : "off")}${icon("arrow")}</button>`).join("")}</section>`).join("")}</div>
        <section class="setup-card"><div class="section-heading"><h2>Configuration checklist</h2><span>${steps.filter((step) => step[2]).length} of ${steps.length} complete</span></div><div class="setup-checklist">${steps.map(([title, description, done, page], index) => `<button class="setup-item" data-page="${page}"><span class="step-number${done ? " done" : ""}">${done ? icon("check") : index + 1}</span><span><strong>${title}</strong><small>${description}</small></span>${icon("arrow")}</button>`).join("")}</div></section>`;
    }

    function renderSecurityChecks() {
      const status = state.modules.security.status;
      const groups = [
        [
          "Protection roles",
          (status.role_checks || [])
            .filter((item) => item.setting === "quarantine_role")
            .map((item) => [
              item.label,
              item.name || "Created by setup",
              item.ready,
            ]),
        ],
        [
          "Discord permissions",
          (status.permission_checks || []).map((item) => [
            item.label,
            item.granted ? "Granted" : "Missing",
            item.granted,
          ]),
        ],
        [
          "Channels",
          (status.channel_checks || [])
            .filter((item) => item.setting === "log_channel")
            .map((item) => [
              item.label,
              item.name
                ? `#${item.name}`
                : item.required
                  ? "Not configured"
                  : "Optional",
              item.ready || !item.required,
            ]),
        ],
      ];
      return `<section class="panel" id="base-protection-readiness"><div class="panel-header"><div><h2>Base protection readiness</h2><p>Quarantine, logging, and the permissions used by your protection modules.</p></div>${badge(status.setup_ready ? "Ready" : "Needs attention", status.setup_ready ? "good" : "warning")}</div><div class="panel-body">${groups.map(([title, items]) => (items.length ? `<div class="checks-group"><h3>${title}</h3>${items.map(([label, detail, ready]) => `<div class="check-row"><span class="check-indicator${ready ? " ready" : ""}">${icon(ready ? "check" : "info")}</span><span>${escape(label)}</span><small>${escape(detail)}</small></div>`).join("")}</div>` : "")).join("") || '<p class="auxiliary-empty">Run setup to create quarantine and logging. Verification resources are optional and configured separately.</p>'}</div><div class="panel-footer"><span>${Number(status.retry_count || 0)} restriction retries awaiting repair</span><span>${Number(status.quarantined || 0)} quarantined / ${Number(status.pending || 0)} pending verification</span></div></section>`;
    }
    function renderRecovery() {
      const data = state.recovery;
      return `<section class="panel" id="security-recovery"><div class="panel-header"><div><h2>Member recovery</h2><p>Review quarantines and pending verification before restoring access.</p></div><button class="icon-button outlined" data-action="refresh-members" aria-label="Refresh members">${icon("refresh")}</button></div><div class="auxiliary-tabs">${[
        ["quarantine", "Quarantined"],
        ["pending", "Awaiting verification"],
      ]
        .map(
          ([kind, label]) =>
            `<button class="tab${kind === data.kind ? " active" : ""}" data-action="member-kind" data-kind="${kind}" aria-pressed="${kind === data.kind}">${label}</button>`,
        )
        .join(
          "",
        )}</div>${data.loading ? '<div class="auxiliary-empty" role="status"><span class="spinner"></span>Loading members...</div>' : data.error ? `<div class="auxiliary-empty inline-error" role="alert">${escape(data.error)}</div>` : data.members.length ? `<div class="member-list">${data.members.map((member) => `<div class="member-recovery-row"><div><strong>${escape(member.display_name || `Member ${member.id}`)}</strong><small>${escape(member.id)}${!member.present ? " / not in member cache" : ""}</small><p>${escape(member.reason || (data.kind === "pending" ? "Awaiting verification" : "Quarantined for review"))}</p></div><button class="button secondary small" data-action="recover-member" data-member-id="${escape(member.id)}" data-recovery="${data.kind === "pending" ? "verify" : "release"}">${data.kind === "pending" ? "Verify member" : "Release member"}</button></div>`).join("")}</div>` : '<p class="auxiliary-empty">No members need attention in this list.</p>'}<div class="panel-footer"><span>${data.total} member${data.total === 1 ? "" : "s"} / page ${data.page}</span><div class="pagination-actions"><button class="button secondary small" data-action="members-page" data-page-number="${data.page - 1}"${data.page <= 1 ? " disabled data-page-unavailable" : ""}>Previous</button><button class="button secondary small" data-action="members-page" data-page-number="${data.page + 1}"${!data.has_more ? " disabled data-page-unavailable" : ""}>Next</button></div></div></section>`;
    }
    async function loadSecurityMembers(
      kind = state.recovery.kind,
      page = state.recovery.page,
    ) {
      if (!draft("security") || state.recovery.loading) return;
      const generation = state.generation;
      Object.assign(state.recovery, { kind, page, loading: true, error: "" });
      if ($("security-recovery"))
        $("security-recovery").outerHTML = renderRecovery();
      try {
        const payload = await api(
          endpoint("security") +
            `/members?kind=${encodeURIComponent(kind)}&page=${page}`,
        );
        if (generation !== state.generation) return;
        Object.assign(state.recovery, {
          members: payload.members || [],
          page: payload.page || page,
          total: payload.total || 0,
          has_more: Boolean(payload.has_more),
          loaded: true,
        });
      } catch (error) {
        if (generation === state.generation) {
          state.recovery.error = error.message;
          state.recovery.loaded = true;
        }
      } finally {
        if (generation === state.generation) {
          state.recovery.loading = false;
          if ($("security-recovery"))
            $("security-recovery").outerHTML = renderRecovery();
          updateActions();
        }
      }
    }
    function transcriptDate(value) {
      const date = new Date(value);
      return Number.isNaN(date.getTime())
        ? "Unknown date"
        : date.toLocaleDateString(undefined, {
            year: "numeric",
            month: "short",
            day: "numeric",
          });
    }
    function renderTranscripts() {
      const data = state.transcripts;
      return `<section class="panel transcript-panel" id="ticket-transcripts"><div class="panel-header"><div><h2>Ticket transcripts</h2><p>Private archives available to this server's administrators.</p></div><button class="icon-button outlined" data-action="refresh-transcripts" aria-label="Refresh transcripts">${icon("refresh")}</button></div><div class="panel-body"><div class="transcript-export"><div class="field"><label for="transcript-channel">Export an open ticket</label><select id="transcript-channel"><option value="">Choose a ticket channel...</option>${optionsFor(
        "channel",
      )
        .map(
          (channel) =>
            `<option value="${escape(channel.id)}">${escape(channel.label)}</option>`,
        )
        .join(
          "",
        )}</select><p class="field-help">Choose an existing ticket channel. A manual export leaves the ticket open.</p></div><button class="button secondary" data-action="export-transcript">Save transcript</button></div></div>${data.loading ? '<div class="auxiliary-empty" role="status"><span class="spinner"></span>Loading archives...</div>' : data.error ? `<div class="auxiliary-empty inline-error" role="alert">${escape(data.error)}</div>` : data.items.length ? `<div class="transcript-list">${data.items.map((item) => `<div class="transcript-row"><span class="module-icon">${icon("ticket")}</span><div class="transcript-copy"><strong>Ticket #${escape(item.ticket_number)}${item.truncated ? ' <span class="badge warning">Partial archive</span>' : ""}</strong><span>${Number(item.message_count || 0).toLocaleString()} messages / ${escape(transcriptDate(item.created_at))}</span><small>Owner ${escape(item.owner_id)} / expires ${escape(transcriptDate(item.expires_at))}</small></div><div class="transcript-actions"><a class="button secondary small" data-transcript-download href="/api/guilds/${encodeURIComponent(state.guildId)}/transcripts/${encodeURIComponent(item.id)}/download" download>Download</a><button class="button danger small" data-action="delete-transcript" data-archive-id="${escape(item.id)}">Delete</button></div></div>`).join("")}</div>` : '<p class="auxiliary-empty">No archived transcripts yet. Close a ticket with transcripts enabled, or export an open ticket above.</p>'}<div class="panel-footer"><span>Up to 5,000 recent messages per archive. Attachment links can expire.</span></div></section>`;
    }
    async function loadTranscripts() {
      if (state.transcripts.loading || !draft("tickets")) return;
      const generation = state.generation;
      state.transcripts.loading = true;
      state.transcripts.error = "";
      if ($("ticket-transcripts"))
        $("ticket-transcripts").outerHTML = renderTranscripts();
      try {
        const payload = await api(
          `/api/guilds/${encodeURIComponent(state.guildId)}/transcripts`,
        );
        if (generation !== state.generation) return;
        Object.assign(state.transcripts, {
          items: payload.transcripts || [],
          loaded: true,
        });
      } catch (error) {
        if (generation === state.generation) {
          state.transcripts.error = error.message;
          state.transcripts.loaded = true;
        }
      } finally {
        if (generation === state.generation) {
          state.transcripts.loading = false;
          if ($("ticket-transcripts"))
            $("ticket-transcripts").outerHTML = renderTranscripts();
          updateActions();
        }
      }
    }
    function renderProtectionModules() {
      const settings = draft("security");
      const status = state.modules.security.status;
      const modules = [
        ["antinuke", "Administrative action protection"],
        ["antiraid", "Join surge and account screening"],
        ["automod", "Message, mention, and content filters"],
        ["verification", "Optional join challenge / independent opt-in"],
      ];
      return `<section class="panel" id="protection-modules"><div class="panel-header"><div><h2>Choose your modules</h2><p>Each protection has its own switch and thresholds. Verification is optional.</p></div></div>${modules
        .map(([key, detail]) => {
          const active = settings.enabled && settings[key];
          const verificationIssue =
            key === "verification" &&
            settings.verification &&
            !status.verification_ready;
          return `<button class="module-row" data-page="${key}"><span class="module-icon">${icon(pages[key].icon)}</span><span class="module-copy"><strong>${pages[key].title}${key === "verification" ? " (optional)" : ""}</strong><small>${detail}</small></span>${badge(verificationIssue ? "Review setup" : active ? "Enabled" : key === "verification" ? "Optional / off" : "Paused", verificationIssue ? "warning" : active ? "good" : "off")}${icon("arrow")}</button>`;
        })
        .join("")}</section>`;
    }
    function renderVerificationReadiness() {
      const status = state.modules.security.status;
      const enabled = state.modules.security.saved.verification;
      const items = [
        ...(status.role_checks || []).filter((item) =>
          ["unverified_role", "verified_role"].includes(item.setting),
        ),
        ...(status.channel_checks || []).filter(
          (item) => item.setting === "verification_channel",
        ),
      ];
      return `<section class="panel" id="verification-readiness"><div class="panel-header"><div><h2>Verification readiness</h2><p>${enabled ? "Checks for your enabled verification module." : "Optional resources are prepared when you post a verification panel."}</p></div>${badge(enabled ? (status.verification_ready ? "Ready" : "Needs attention") : "Not enabled", enabled ? (status.verification_ready ? "good" : "warning") : "off")}</div><div class="panel-body padded"><p class="field-help">${enabled ? "New members are required to verify. Review any missing module resources below." : "Your server can use Anti-Nuke, Anti-Raid, and auto moderation without these resources."}</p>${items.map((item) => `<div class="check-row"><span class="check-indicator${item.ready ? " ready" : !enabled ? " optional" : ""}">${icon(item.ready ? "check" : "info")}</span><span>${escape(item.label)}</span><small>${item.name ? escape(item.name) : !enabled ? "Created when enabled" : "Needs repair"}</small></div>`).join("")}</div></section>`;
    }
    function securityActionPanel() {
      if (state.page === "setup") {
        const ready = state.modules.security.status.setup_ready;
        return `<section class="panel setup-start" id="base-protection-setup"><div class="panel-header"><div><h2>Set up protection</h2><p>Automatic setup, just like the /security setup command.</p></div>${badge(ready ? "Base ready" : "Start here", ready ? "good" : "off")}</div><div class="panel-body"><div class="action-row setup-actions"><p>Create or repair the quarantine role, security log channel, and protection permissions in one step. No role or channel selection is required. Verification stays optional and is only prepared if you already enabled it.</p><button class="button primary" data-action="setup-security">${ready ? "Run protection setup" : "Set up protection"}</button><button class="button secondary" data-action="repair-security">Repair &amp; retry</button></div>${isDirty("security") ? '<p class="setup-draft-note">Setup uses your saved security policy. Other unsaved edits will remain drafts after setup completes.</p>' : ""}</div></section>`;
      }
      if (state.page === "verification")
        return `<section class="panel"><div class="panel-header"><div><h2>Verification panel</h2><p>Opt in when a verification gate fits your community.</p></div>${badge(draft("security").verification ? "Enabled" : "Optional / off", draft("security").verification ? "good" : "off")}</div><div class="panel-body"><div class="action-row"><p>Set up verification to create any missing roles and post the panel. Leave the channel blank to create one automatically, or select an existing channel above. This enables verification; it is not needed for base protection. Other unsaved security edits remain drafts.</p><button class="button secondary" data-action="post-verification">Set up verification</button></div></div></section>${renderVerificationReadiness()}`;
      if (state.page === "antiraid") {
        const status = state.modules.security.status;
        const active = Boolean(status.raid_active || status.raid?.active);
        return `<section class="panel"><div class="panel-header"><div><h2>Raid hold</h2><p>Manually start a hold during an incident, or end the current hold.</p></div>${badge(active ? "Hold active" : "No active hold", active ? "warning" : "good")}</div><div class="panel-body"><div class="action-row"><p>New arrivals are quarantined while a hold is active. Ending a hold does not release existing quarantines.</p><button class="button ${active ? "secondary" : "danger"}" data-action="toggle-raid" data-active="${!active}">${active ? "End raid hold" : "Start raid hold"}</button></div></div></section>`;
      }
      return "";
    }
    function renderSecurity() {
      const settings = draft("security");
      const aside = {
        setup: [
          "A solid foundation",
          "One setup action creates quarantine and logging automatically. The optional verification module has a separate setup flow. Place the bot above the roles it manages.",
          "Review before releasing",
          "Use member recovery to release quarantined members or manually verify trusted arrivals. Repair retries failed restrictions without changing your protection switches.",
        ],
        antinuke: [
          "Protection with a clear purpose",
          "Anti-Nuke watches audit log actions. Immediate threats such as dangerous permission changes may trigger a response before the action threshold is reached.",
          "Start with quarantine",
          "Quarantine is the most reversible response. Keep the bot's role above roles it needs to remove, and grant the audit log and moderation permissions it needs.",
        ],
        antiraid: [
          "Tune to your community",
          "A busy public event can look like a raid. Choose a join threshold above your typical traffic and review quarantined arrivals after an incident.",
          "One shared bot policy",
          "Untrusted bot blocking is configured under Anti-Nuke. The same switch is used by join protection.",
        ],
        automod: [
          "A little room for conversation",
          "Start with generous thresholds and tighten them after seeing real traffic. Use channel and role exemptions for bots, staff workflows, and high-volume spaces.",
          "Keep filters specific",
          "Use clear words, phrases, and attachment extensions. Trusted people bypass security; moderation exemptions affect message checks.",
        ],
        verification: [
          "Set up the gate first",
          "Verification is optional. Run base protection setup first, then use Set up verification to create its roles, channel, and panel automatically. You can also choose an existing channel.",
          "When verification is disabled",
          "Pending member gates are released where permissions allow. Quarantined members remain restricted until reviewed and released.",
        ],
        trust: [
          "Trust is a meaningful permission",
          "A trusted role or user can bypass security checks. Do not trust broad member roles, @everyone, or the protection roles.",
          "Exempt only what you need",
          "Channel and role exemptions apply to auto moderation. Use these for busy channels instead of granting a full security bypass.",
        ],
      }[state.page];
      const problems = state.modules.security.status.problems || [];
      return `${state.page !== "setup" ? `<div class="master-banner${settings.enabled ? " good" : ""}">${icon("shield")}<span>${settings.enabled ? "Server protection is enabled. Your saved module settings are active." : "The server protection master switch is off. Module settings will take effect once protection is enabled."}</span><button class="text-button" data-page="setup">${settings.enabled ? "Manage" : "Enable protection"}</button></div>` : ""}${problems.length ? `<div class="master-banner">${icon("info")}<span>${escape(problems.join(" "))}</span></div>` : ""}<div class="section-layout"><div class="form-stack">${state.page === "setup" ? securityActionPanel() + renderSecurityChecks() : ""}${securitySections[state.page].map((section) => panel("security", section)).join("")}${state.page !== "setup" ? securityActionPanel() : ""}${state.page === "setup" ? renderProtectionModules() + renderRecovery() : ""}</div><aside class="section-aside">${note(aside[0], aside[1], pages[state.page].icon)}${note(aside[2], aside[3])}</aside></div>`;
    }
    function renderGeneral() {
      return `<div class="section-layout"><div class="form-stack">${generalSections[state.page].map((section) => panel("general", section)).join("")}</div><aside class="section-aside">${state.page === "economy" ? note("A sustainable economy", "Rewards apply to future claims. Starting balances apply to new accounts. Changing settings does not rewrite balances or transaction history.", "coins") + note("Choose useful limits", "Work reward limits must fit within the transaction limit. Cooldowns use seconds so you can tune short events and longer reward cycles precisely.") : note("Your bot, your defaults", "Command prefixes are specific to this server. The activity is shared across the whole bot and updates all connected servers.", "settings") + note("Counting without the noise", "Ignore command channels, spam channels, or bot-focused roles. New counting settings affect future messages; existing counts are preserved.")}</aside></div>`;
    }
    function welcomeSections(event = state.event) {
      const prefix = `${event}.`;
      const sections = [
        {
          title: event === "welcome" ? "Welcome message" : "Goodbye message",
          fields: [
            field(
              prefix + "enabled",
              event === "welcome"
                ? "Send a welcome message"
                : "Send a goodbye message",
              "toggle",
              event === "welcome"
                ? "Greet new members when they join your server."
                : "Send a message when a member leaves your server.",
            ),
            field(
              prefix + "channel_id",
              "Message channel",
              "channel",
              "Choose a text channel the bot can send messages to.",
            ),
            field(
              prefix + "content",
              "Message text",
              "textarea",
              "Supports Discord formatting and the placeholders below.",
              { maxLength: 2000, rows: 4 },
            ),
          ],
        },
        {
          title: "Embed",
          description:
            "Add a structured message with your community's colors and imagery.",
          fields: [
            field(prefix + "embed.enabled", "Include an embed", "toggle"),
            field(prefix + "embed.title", "Title", "text", "", {
              maxLength: 256,
            }),
            field(prefix + "embed.description", "Description", "textarea", "", {
              maxLength: 4096,
              rows: 4,
            }),
            field(
              prefix + "embed.color",
              "Accent color",
              "text",
              "Six-digit hex color, for example #5865f2.",
              { color: true, maxLength: 7 },
            ),
            field(prefix + "embed.author", "Author", "text", "", {
              maxLength: 256,
            }),
            field(prefix + "embed.footer", "Footer", "text", "", {
              maxLength: 2048,
            }),
            field(prefix + "embed.thumbnail", "Thumbnail", "select", "", {
              choices: [
                ["none", "No thumbnail"],
                ["avatar", "Member avatar"],
                ["server", "Server icon"],
              ],
            }),
            field(
              prefix + "embed.image_url",
              "Image URL",
              "text",
              "A complete HTTP(S) URL, {avatar}, or {server_icon}.",
              { maxLength: 2048 },
            ),
          ],
        },
        {
          title: "Delivery options",
          fields: [
            field(
              prefix + "ignore_bots",
              "Ignore bot accounts",
              "toggle",
              "Skip this event when a bot joins or leaves.",
            ),
            field(
              prefix + "mention_user",
              "Allow member mention",
              "toggle",
              "Allow the member placeholder to notify the member.",
            ),
            number(
              prefix + "delete_after",
              "Auto-delete after (seconds)",
              0,
              3600,
              "Set to 0 to keep the message.",
            ),
          ],
        },
      ];
      if (event === "welcome")
        sections[2].fields.push(
          field(
            prefix + "dm_enabled",
            "Send a private welcome",
            "toggle",
            "Also send the welcome as a direct message when the member's DMs are open.",
          ),
          field(
            prefix + "role_ids",
            "Assign roles on join",
            "roles",
            "Only roles below the bot and without administrator permission can be assigned.",
            { assignable: true },
          ),
        );
      return sections;
    }
    function renderWelcome() {
      const settings = draft("welcome");
      return `<div class="tabs" role="tablist" aria-label="Member message event">${["welcome", "leave"].map((event) => `<button class="tab${state.event === event ? " active" : ""}" data-event="${event}" id="tab-${event}" role="tab" aria-selected="${state.event === event}" aria-controls="welcome-editor" tabindex="${state.event === event ? "0" : "-1"}">${event === "welcome" ? "Welcome message" : "Goodbye message"}${settings[event].enabled ? '<i class="status-dot" aria-label="Enabled"></i>' : ""}</button>`).join("")}</div><div class="welcome-layout"><div id="welcome-editor" class="form-stack" role="tabpanel" aria-labelledby="tab-${state.event}">${welcomeSections()
        .map((section, index) =>
          panel("welcome", {
            ...section,
            ...(index === 0
              ? {
                  footer: `<div><span>Make it personal</span><div class="placeholder-list">${Object.entries(
                    state.metadata.placeholders || {},
                  )
                    .map(
                      ([key, label]) =>
                        `<button class="placeholder-chip" data-placeholder="{${key}}" title="${escape(label)}">{${key}}</button>`,
                    )
                    .join("")}</div></div>`,
                }
              : {}),
          }),
        )
        .join(
          "",
        )}</div><aside class="preview-aside"><div class="preview-label">LIVE PREVIEW<span class="badge">SAMPLE MEMBER</span></div><div class="discord-preview"><div id="preview-channel" class="preview-channel"></div><div class="preview-message"><div id="preview-avatar" class="avatar preview-avatar">S</div><div class="preview-message-body"><div class="preview-author"><strong id="preview-bot-name">${escape(state.bot.name || "SSupport")}</strong><span class="app-label">APP</span><time>Today at 12:00</time></div><div id="preview-content" class="preview-content"></div><div id="preview-embed" class="preview-embed"><div id="preview-thumbnail" class="avatar preview-thumbnail">A</div><div id="preview-embed-author" class="embed-author"></div><h3 id="preview-embed-title"></h3><div id="preview-embed-description" class="embed-description"></div><img id="preview-image" class="preview-image" alt="Embed image preview" hidden/><div id="preview-embed-footer" class="embed-footer"></div></div></div></div></div><p class="preview-caption">A close approximation of your Discord message. Placeholders use a sample member named Alex.</p><button class="button secondary preview-test" data-action="test-welcome">${icon("arrow")}Send a test to Discord</button><p class="field-help">Tests use your saved settings and selected channel. Save changes before testing.</p><div style="margin-top:28px">${note("Every arrival is a first impression", "Keep it brief, give members one useful next step, and preview your message before turning it on.", "wave")}</div></aside></div>`;
    }
    function sampleTemplate(value) {
      const guild = state.metadata.guild;
      const values = {
        user: "@Alex",
        user_name: "alex",
        display_name: "Alex",
        user_id: "123456789012345678",
        server: guild.name,
        member_count: Number(guild.member_count || 0).toLocaleString(),
        avatar: "",
        server_icon: guild.icon_url || "",
      };
      return String(value || "").replace(
        /\{(user|user_name|display_name|user_id|server|member_count|avatar|server_icon)\}/g,
        (match, key) => values[key] ?? match,
      );
    }
    function previewText(target, value) {
      target.replaceChildren();
      const rendered = sampleTemplate(value);
      let cursor = 0;
      for (const match of rendered.matchAll(/(\*\*[^*]+\*\*|`[^`]+`|@Alex)/g)) {
        target.append(
          document.createTextNode(rendered.slice(cursor, match.index)),
        );
        const text = match[0];
        const element = document.createElement(
          text === "@Alex" ? "span" : text.startsWith("**") ? "strong" : "code",
        );
        if (text === "@Alex") {
          element.className = "preview-mention";
          element.textContent = text;
        } else
          element.textContent = text.slice(
            text.startsWith("**") ? 2 : 1,
            text.startsWith("**") ? -2 : -1,
          );
        target.append(element);
        cursor = match.index + text.length;
      }
      target.append(document.createTextNode(rendered.slice(cursor)));
    }
    function renderPreview() {
      if (
        state.page !== "welcome" ||
        !draft("welcome") ||
        !$("preview-content")
      )
        return;
      const current = draft("welcome")[state.event];
      const embed = current.embed;
      const channel = state.metadata.channels.find(
        (item) => String(item.id) === current.channel_id,
      );
      $("preview-channel").textContent =
        `# ${channel?.name || "choose-a-channel"}`;
      avatar("preview-avatar", state.bot.name, state.bot.avatar_url);
      previewText($("preview-content"), current.content);
      $("preview-embed").hidden = !embed.enabled;
      $("preview-embed").style.borderLeftColor = /^#[a-f0-9]{6}$/i.test(
        embed.color,
      )
        ? embed.color
        : "#5865f2";
      for (const key of ["title", "description", "author", "footer"])
        previewText($("preview-embed-" + key), embed[key]);
      $("preview-thumbnail").hidden = embed.thumbnail === "none";
      avatar(
        "preview-thumbnail",
        embed.thumbnail === "server" ? state.metadata.guild.name : "Alex",
        embed.thumbnail === "server" ? state.metadata.guild.icon_url : "",
      );
      const imageUrl = safeImage(sampleTemplate(embed.image_url));
      const image = $("preview-image");
      image.hidden = !imageUrl;
      if (imageUrl && image.getAttribute("src") !== imageUrl)
        image.src = imageUrl;
      if (!imageUrl) image.removeAttribute("src");
    }
    const defaultPanel = {
      serial: null,
      title: "Support Tickets",
      description: "Open a private ticket with the support team.",
      color: 5793266,
      button_label: "Open Ticket",
      button_style: "green",
      category_id: null,
      staff_role_ids: [],
      open_ping_role_ids: [],
      ticket_message:
        "Please describe your issue. A member of the support team will be with you shortly.",
      channel_name: "ticket-{number}",
      max_open_per_user: 1,
      allow_close_requests: true,
      transcript_enabled: true,
      transcript_retention_days: 30,
      panel_channel_id: null,
      panel_message_id: null,
    };
    function renderTickets() {
      const panels = draft("tickets");
      return `<div class="ticket-toolbar"><span>${panels.length} support panel${panels.length === 1 ? "" : "s"}</span><button class="button primary" data-action="add-ticket">${icon("plus")}Create panel</button></div>${
        panels.length
          ? panels
              .map((item, index) => {
                const specs = [
                  field(`${index}.title`, "Panel title", "text", "", {
                    maxLength: 256,
                    required: true,
                  }),
                  field(
                    `${index}.description`,
                    "Panel description",
                    "textarea",
                    "",
                    { maxLength: 4096 },
                  ),
                  number(
                    `${index}.color`,
                    "Embed color (decimal)",
                    0,
                    16777215,
                    "For example: 5793266 is Discord blurple.",
                  ),
                  field(`${index}.button_label`, "Button label", "text", "", {
                    maxLength: 80,
                    required: true,
                  }),
                  field(`${index}.button_style`, "Button color", "select", "", {
                    choices: [
                      ["green", "Green"],
                      ["blurple", "Blurple"],
                      ["gray", "Gray"],
                      ["red", "Red"],
                    ],
                  }),
                  field(
                    `${index}.category_id`,
                    "Ticket category",
                    "category",
                    "New ticket channels are created in this category.",
                  ),
                  field(
                    `${index}.staff_role_ids`,
                    "Support staff roles",
                    "roles",
                    "These roles can access and manage tickets.",
                  ),
                  field(
                    `${index}.open_ping_role_ids`,
                    "Roles notified when a ticket opens",
                    "roles",
                  ),
                  field(
                    `${index}.ticket_message`,
                    "First ticket message",
                    "textarea",
                    "Posted inside each new ticket.",
                    { maxLength: 4096 },
                  ),
                  field(
                    `${index}.channel_name`,
                    "Channel name template",
                    "text",
                    "Supports {number}, {serial}, and {user}.",
                    { maxLength: 100, required: true },
                  ),
                  number(
                    `${index}.max_open_per_user`,
                    "Open tickets per member",
                    1,
                    10,
                  ),
                  field(
                    `${index}.transcript_enabled`,
                    "Save a transcript before closing",
                    "toggle",
                    "Archive this panel's ticket messages before deleting a channel. Export failures stop the close so messages are not lost.",
                  ),
                  number(
                    `${index}.transcript_retention_days`,
                    "Transcript retention (days)",
                    1,
                    365,
                    "Archives are automatically deleted after this period. Existing archive expiration dates stay the same.",
                  ),
                  field(
                    `${index}.allow_close_requests`,
                    "Allow close requests",
                    "toggle",
                    "Let ticket owners request a staff-approved close.",
                  ),
                ];
                const postChannel =
                  state.posts[index] ?? item.panel_channel_id ?? "";
                return `<details class="panel ticket-card" data-ticket-index="${index}"${state.openTickets.has(index) ? " open" : ""}><summary><span class="module-icon">${icon("ticket")}</span><span class="ticket-title"><strong data-ticket-title="${index}">${escape(item.title || "Untitled panel")}</strong><small>${item.serial ? `Panel #${escape(item.serial)}` : "New panel \u00b7 save to create"}</small></span>${badge(item.panel_message_id ? "Published" : "Draft", item.panel_message_id ? "good" : "off")}</summary><div class="panel-body">${specs.map((spec) => inputField("tickets", spec, get(panels, spec.path))).join("")}</div><div class="ticket-post"><div class="field"><label for="post-channel-${index}">Publish in channel</label><select id="post-channel-${index}" data-post-channel="${index}"><option value="">Choose a channel\u2026</option>${optionsFor(
                  "channel",
                  [postChannel],
                )
                  .map(
                    (channel) =>
                      `<option value="${escape(channel.id)}"${String(postChannel) === channel.id ? " selected" : ""}>${escape(channel.label)}</option>`,
                  )
                  .join(
                    "",
                  )}</select><p class="field-help">Save this panel before publishing to Discord.</p></div><div class="ticket-post-actions"><button class="button danger small" data-action="remove-ticket" data-index="${index}">Delete panel</button><button class="button secondary small" data-action="post-ticket" data-index="${index}">${item.panel_message_id ? "Refresh panel" : "Post panel"}</button></div></div></details>`;
              })
              .join("")
          : `<section class="panel empty-tickets">${icon("ticket")}<h2>A better way to offer support.</h2><p>Create your first panel so members can open a private conversation with your team.</p><button class="button secondary" data-action="add-ticket">${icon("plus")}Create your first panel</button></section>`
      }<div class="resource-note">${icon("info")}<span>Each panel has its own staff roles, ticket limit, and channel template. Saving updates existing published panels. Deleting a panel retires its posted message; active ticket conversations are preserved.</span></div>${renderTranscripts()}`;
    }
    function render() {
      navigation();
      const page = pages[state.page];
      $("page-title").textContent = page.title;
      $("breadcrumb-page").textContent = page.title;
      $("breadcrumb-server").textContent =
        state.metadata?.guild.name || "Dashboard";
      $("page-eyebrow").textContent = page.eyebrow;
      $("page-description").textContent = page.description;
      document.title = `${page.title} \u00b7 SSupport`;
      if (!state.metadata) return;
      const module = page.module;
      const html =
        module && !draft(module)
          ? unavailable(module)
          : state.page === "overview"
            ? renderOverview()
            : state.page === "welcome"
              ? renderWelcome()
              : state.page === "tickets"
                ? renderTickets()
                : state.page === "webhooks"
                  ? webhooks.render()
                  : module === "security"
                    ? renderSecurity()
                    : renderGeneral();
      $("page-content").innerHTML = html;
      const aside = $("page-content").querySelector(".section-aside");
      const sections = Array.from(
        $("page-content").querySelectorAll(".form-stack > .panel"),
      );
      if (aside && sections.length > 1) {
        const links = sections
          .map((section, index) => {
            if (!section.id) section.id = `section-${state.page}-${index}`;
            const title = section.querySelector("h2")?.textContent;
            return title ? `<a href="#${section.id}">${escape(title)}</a>` : "";
          })
          .join("");
        aside.insertAdjacentHTML(
          "afterbegin",
          `<nav class="section-nav" aria-label="On this page"><h2>On this page</h2>${links}</nav>`,
        );
      }
      $("page-content").classList.remove("page-enter");
      void $("page-content").offsetWidth;
      $("page-content").classList.add("page-enter");
      $("page-content")
        .querySelectorAll("details[data-ticket-index]")
        .forEach((details) =>
          details.addEventListener("toggle", () => {
            const index = Number(details.dataset.ticketIndex);
            if (details.open) state.openTickets.add(index);
            else state.openTickets.delete(index);
          }),
        );
      $("preview-image")?.addEventListener("error", () => {
        $("preview-image").hidden = true;
      });
      renderPreview();
      webhooks.preview();
      updateActions();
      if (state.page === "webhooks") webhooks.enter();
    }
    function navigate(page) {
      if (busy() || !pages[page]) return;
      state.page = page;
      state.focusedField = "";
      closeNavigation();
      $("search-results").hidden = true;
      $("settings-search").value = "";
      clearNotice();
      render();
      if (page === "setup" && !state.recovery.loaded) loadSecurityMembers();
      if (page === "tickets" && !state.transcripts.loaded) loadTranscripts();
      window.scrollTo({ top: 0, behavior: "instant" });
      $("main").focus({ preventScroll: true });
    }
    function updateActions() {
      const locked = busy();
      $("guild-select").disabled = locked || !state.guilds.length;
      $("logout").disabled = locked;
      $("refresh-button").disabled = locked || !state.authenticated;
      $("retry-button").disabled = locked;
      const module = pages[state.page].module;
      const dirty = module && isDirty(module);
      $("save-bar").hidden = !dirty || !state.metadata || !state.authenticated;
      $("save-title").textContent = state.saving
        ? "Saving your changes\u2026"
        : "You have unsaved changes";
      $("save-description").textContent = module
        ? `Applies ${moduleLabels[module]} settings for this server.`
        : "Save to apply your settings.";
      $("save-button").disabled = locked || !dirty || !state.bot.online;
      $("save-button").querySelector("span").textContent = state.saving
        ? "Saving\u2026"
        : "Save changes";
      $("discard-button").disabled = locked || !dirty;
      $("page-content")
        .querySelectorAll("input, textarea, select, button")
        .forEach((input) => {
          input.disabled =
            locked ||
            input.hasAttribute("data-unassignable") ||
            input.hasAttribute("data-page-unavailable") ||
            (input.dataset.path === "general.activity" && !state.canManageBot);
        });
      $("navigation")
        .querySelectorAll("button")
        .forEach((button) => {
          button.disabled = locked;
        });
      for (const button of $("page-content").querySelectorAll(
        "[data-action]",
      )) {
        const action = button.dataset.action;
        const cleanSecurityRequired = [
          "repair-security",
          "recover-member",
          "toggle-raid",
        ].includes(action);
        if (cleanSecurityRequired)
          button.disabled = locked || !state.bot.online || isDirty("security");
        if (action === "setup-security")
          button.disabled = locked || !state.bot.online;
        if (action === "post-verification")
          button.disabled = locked || !state.bot.online;
        if (action === "test-welcome")
          button.disabled =
            locked ||
            !state.bot.online ||
            isDirty("welcome") ||
            !state.modules.welcome?.saved?.[state.event]?.channel_id;
        if (action === "post-ticket") {
          const index = Number(button.dataset.index);
          button.disabled =
            locked ||
            !state.bot.online ||
            isDirty("tickets") ||
            !draft("tickets")?.[index]?.serial ||
            !(
              state.posts[index] || draft("tickets")?.[index]?.panel_channel_id
            );
        }
      }
      webhooks.updateActions(locked);
    }
    function changeInput(input) {
      if (busy() || !input.dataset.module || !input.dataset.path) return;
      const module = input.dataset.module;
      const data = draft(module);
      if (!data) return;
      let value;
      if (input.dataset.option) {
        const details = input.closest(".multi-select");
        value = Array.from(
          details.querySelectorAll("input[data-option]:checked"),
          (option) => option.dataset.option,
        );
        details.querySelector("[data-selection-label]").textContent =
          value.length ? `${value.length} selected` : "Choose options\u2026";
      } else if (input.type === "checkbox") value = input.checked;
      else if (input.type === "number")
        value = input.value === "" ? null : Number(input.value);
      else if (input.dataset.list)
        value = [
          ...new Set(
            input.value
              .split(/[\n,]/)
              .map((item) => item.trim())
              .filter(Boolean),
          ),
        ];
      else if (input.dataset.nullable === "true") value = input.value || null;
      else value = input.value;
      set(data, input.dataset.path, value);
      if (module === "tickets" && input.dataset.path.endsWith(".title")) {
        const heading = $("page-content").querySelector(
          `[data-ticket-title="${input.dataset.path.split(".")[0]}"]`,
        );
        if (heading) heading.textContent = value || "Untitled panel";
      }
      navigation();
      renderPreview();
      updateActions();
    }
    function warnings(payload, fallback) {
      const list =
        payload.warnings || (payload.warning ? [payload.warning] : []);
      const messages = Array.isArray(list) ? list : [String(list)];
      showNotice(
        [payload.message || fallback, ...messages].filter(Boolean).join(" "),
        messages.length ? "warning" : "success",
      );
    }
    async function reloadModule(module, preserveNotice = false) {
      const guildId = state.guildId;
      const generation = state.generation;
      const payload = await api(endpoint(module));
      if (
        generation !== state.generation ||
        guildId !== state.guildId ||
        !state.authenticated
      )
        return;
      storeModule(module, payload);
      if (module === "welcome") state.metadata = payload;
      if (!preserveNotice) clearNotice();
      render();
      return payload;
    }
    async function saveSettings() {
      const module = pages[state.page].module;
      if (!module || busy() || !isDirty(module)) return;
      const invalid = $("page-content").querySelector(
        "input:invalid, textarea:invalid, select:invalid",
      );
      if (invalid) {
        invalid.closest("details")?.setAttribute("open", "");
        invalid.reportValidity();
        return;
      }
      state.saving = true;
      clearNotice();
      updateActions();
      const data = state.modules[module];
      const generation = state.generation;
      try {
        const payload = await api(endpoint(module), {
          method: "PUT",
          timeout: 135000,
          body: {
            [module === "tickets" ? "panels" : "settings"]: clone(data.draft),
            revision: data.revision,
          },
        });
        if (generation !== state.generation || !state.authenticated) return;
        storeModule(module, payload);
        if (module === "welcome") state.metadata.settings = payload.settings;
        render();
        warnings(payload, "Changes saved. Your bot is using these settings.");
      } catch (error) {
        if (state.authenticated)
          showNotice(
            error.status === 409
              ? "These settings changed elsewhere. Your edits are still here. Reload the saved version before trying again."
              : error.message,
            error.status === 409 ? "warning" : "error",
            error.status === 409,
          );
      } finally {
        state.saving = false;
        updateActions();
      }
    }
    async function performAction(operation, fallback) {
      if (busy() || !state.bot.online) return;
      state.action = true;
      clearNotice();
      updateActions();
      try {
        const result = await operation();
        if (state.authenticated) warnings(result || {}, fallback);
      } catch (error) {
        if (state.authenticated) showNotice(error.message, "error");
      } finally {
        state.action = false;
        updateActions();
      }
    }
    async function refreshSecurityPreservingDraft(previous, appliedKeys = []) {
      await refreshMetadata();
      const payload = await api(endpoint("security"));
      storeModule("security", payload);
      for (const [key, value] of Object.entries(previous.draft)) {
        if (
          !appliedKeys.includes(key) &&
          JSON.stringify(value) !== JSON.stringify(previous.saved[key])
        ) {
          state.modules.security.draft[key] = clone(value);
        }
      }
      render();
    }
    async function refreshMetadata() {
      const metadata = await api(endpoint("welcome"));
      state.metadata = { ...metadata, settings: state.metadata.settings };
    }
    async function handleAction(button) {
      if (busy()) return;
      const action = button.dataset.action;
      const module = pages[state.page].module;
      if (action === "refresh-transcripts") return loadTranscripts();
      if (action === "refresh-members") return loadSecurityMembers();
      if (action === "member-kind")
        return loadSecurityMembers(button.dataset.kind, 1);
      if (action === "members-page")
        return loadSecurityMembers(
          state.recovery.kind,
          Number(button.dataset.pageNumber),
        );
      if (action === "export-transcript") {
        const channel = $("transcript-channel").value;
        if (!channel) {
          showNotice("Choose an existing ticket channel to export.", "warning");
          return;
        }
        await performAction(async () => {
          const result = await api(
            `/api/guilds/${encodeURIComponent(state.guildId)}/tickets/${encodeURIComponent(channel)}/transcript`,
            { method: "POST", body: {} },
          );
          await loadTranscripts();
          return result;
        }, "Transcript archived. Download it from the list below.");
        return;
      }
      if (action === "delete-transcript") {
        if (
          !window.confirm(
            "Permanently delete this archived transcript? The ticket channel and other archives will not change.",
          )
        )
          return;
        await performAction(async () => {
          const result = await api(
            `/api/guilds/${encodeURIComponent(state.guildId)}/transcripts/${encodeURIComponent(button.dataset.archiveId)}`,
            { method: "DELETE", body: {} },
          );
          await loadTranscripts();
          return result;
        }, "Transcript deleted.");
        return;
      }
      if (action === "recover-member") {
        if (isDirty("security")) return;
        const recovery = button.dataset.recovery;
        if (
          !window.confirm(
            `${recovery === "verify" ? "Manually verify" : "Release"} member ${button.dataset.memberId} and restore their server access where permissions allow?`,
          )
        )
          return;
        await performAction(async () => {
          const result = await api(
            endpoint("security") +
              `/members/${encodeURIComponent(button.dataset.memberId)}/${recovery}`,
            { method: "POST", body: {} },
          );
          await reloadModule("security", true);
          await loadSecurityMembers();
          return result;
        }, "Member recovery completed.");
        return;
      }
      if (action === "repair-security") {
        if (isDirty("security")) return;
        await performAction(async () => {
          const result = await api(endpoint("security") + "/repair", {
            method: "POST",
            timeout: 135000,
            body: {},
          });
          await refreshMetadata();
          await reloadModule("security", true);
          await loadSecurityMembers();
          return result;
        }, "Protection restrictions repaired and pending gates retried.");
        return;
      }
      if (action === "reload-module") {
        state.action = true;
        updateActions();
        try {
          await reloadModule(button.dataset.module);
        } catch (error) {
          showNotice(error.message, "error");
        } finally {
          state.action = false;
          updateActions();
        }
      } else if (action === "add-ticket") {
        const panels = draft("tickets");
        panels.push(clone(defaultPanel));
        state.openTickets.add(panels.length - 1);
        render();
      } else if (action === "remove-ticket") {
        const index = Number(button.dataset.index);
        if (
          !window.confirm(
            "Delete this ticket panel when you save? Its published message will be retired. Existing ticket conversations will remain.",
          )
        )
          return;
        draft("tickets").splice(index, 1);
        state.openTickets.clear();
        state.posts = {};
        render();
      } else if (action === "test-welcome") {
        await performAction(
          () =>
            api(`/api/guilds/${encodeURIComponent(state.guildId)}/test`, {
              method: "POST",
              body: { event: state.event },
            }),
          "Test message sent using your saved settings.",
        );
      } else if (action === "post-ticket") {
        const index = Number(button.dataset.index);
        const item = draft("tickets")[index];
        const channelId = state.posts[index] || item.panel_channel_id;
        if (!item.serial || !channelId || isDirty("tickets")) return;
        await performAction(async () => {
          const result = await api(
            `/api/guilds/${encodeURIComponent(state.guildId)}/tickets/${encodeURIComponent(item.serial)}/post`,
            { method: "POST", body: { channel_id: channelId } },
          );
          await reloadModule("tickets", true);
          return result;
        }, "Ticket panel published to Discord.");
      } else if (module === "security") {
        if (action === "setup-security") {
          if (
            isDirty("security") &&
            !window.confirm(
              "Set up and enable base protection using your saved security policy? The bot creates quarantine and logging automatically. Disabled verification stays off, and other unsaved edits remain drafts.",
            )
          )
            return;
          const previous = clone(state.modules.security);
          await performAction(async () => {
            const result = await api(endpoint("security") + "/setup", {
              method: "POST",
              timeout: 135000,
              body: {},
            });
            await refreshSecurityPreservingDraft(previous, ["enabled"]);
            return result;
          }, "Base protection is ready. Verification remains an independent optional module.");
        } else if (action === "post-verification") {
          const channelId = draft("security").verification_channel;
          if (
            !window.confirm(
              channelId
                ? "Create any missing verification roles, post the panel to the selected channel, and enable member verification? Other unsaved security edits will remain drafts."
                : "Create any missing verification roles and channel, post the panel, and enable member verification? Other unsaved security edits will remain drafts.",
            )
          )
            return;
          const previous = clone(state.modules.security);
          await performAction(async () => {
            const result = await api(endpoint("security") + "/panel", {
              method: "POST",
              timeout: 135000,
              body: channelId ? { channel_id: channelId } : {},
            });
            await refreshSecurityPreservingDraft(previous, [
              "verification",
              "verification_channel",
            ]);
            return result;
          }, "Verification panel posted and the optional verification module enabled.");
        } else if (action === "toggle-raid") {
          if (isDirty("security")) return;
          const active = button.dataset.active === "true";
          if (
            active &&
            !window.confirm(
              "Start a raid hold? New arrivals will be quarantined for the configured hold duration.",
            )
          )
            return;
          await performAction(
            async () => {
              const result = await api(endpoint("security") + "/raid", {
                method: "POST",
                body: { active },
              });
              await reloadModule("security", true);
              return result;
            },
            active ? "Raid hold started." : "Raid hold ended.",
          );
        }
      }
    }
    function closeNavigation() {
      const wasOpen = $("sidebar").classList.contains("open");
      $("sidebar").classList.remove("open");
      $("sidebar").inert = window.matchMedia("(max-width: 820px)").matches;
      $("sidebar-backdrop").hidden = true;
      $("mobile-menu").setAttribute("aria-expanded", "false");
      document.querySelector(".main-shell").inert = false;
      document.body.classList.remove("navigation-open");
      if (wasOpen) $("mobile-menu").focus({ preventScroll: true });
    }
    function openNavigation() {
      $("sidebar").inert = false;
      $("sidebar").classList.add("open");
      $("sidebar-backdrop").hidden = false;
      $("mobile-menu").setAttribute("aria-expanded", "true");
      document.querySelector(".main-shell").inert = true;
      document.body.classList.add("navigation-open");
      $("sidebar").querySelector("a, button, select")?.focus();
    }
    function insertPlaceholder(token) {
      const current = $(state.focusedField);
      const fallback = $(`input-welcome-${state.event}-content`);
      const target =
        current?.dataset.module === "welcome" &&
        ["text", "textarea"].includes(current.type)
          ? current
          : fallback;
      if (!target || target.disabled) return;
      const start = target.selectionStart ?? target.value.length;
      const end = target.selectionEnd ?? start;
      if (
        target.maxLength > 0 &&
        target.value.length - (end - start) + token.length > target.maxLength
      )
        return;
      target.setRangeText(token, start, end, "end");
      changeInput(target);
      target.focus();
    }
    function searchIndex() {
      const result = [];
      for (const [key, page] of Object.entries(pages))
        result.push({
          page: key,
          label: page.title,
          description: page.description,
        });
      for (const sections of [securitySections, generalSections])
        for (const [page, groups] of Object.entries(sections))
          for (const group of groups)
            for (const spec of group.fields)
              result.push({
                page,
                label: spec.label,
                description: `${pages[page].title} \u00b7 ${spec.help || group.title}`,
                path: spec.path,
                module: pages[page].module,
              });
      for (const event of ["welcome", "leave"])
        for (const group of welcomeSections(event))
          for (const spec of group.fields)
            result.push({
              page: "welcome",
              event,
              label: `${event === "welcome" ? "Welcome" : "Goodbye"}: ${spec.label}`,
              description: spec.help || group.title,
              path: spec.path,
              module: "welcome",
            });
      return result;
    }
    const searchEntries = searchIndex();
    function searchSettings() {
      const query = $("settings-search").value.trim().toLowerCase();
      if (!query) {
        $("search-results").hidden = true;
        return;
      }
      const words = query.split(/\s+/);
      const results = searchEntries
        .filter((entry) =>
          words.every((word) =>
            `${entry.label} ${entry.description} ${entry.path || ""}`
              .toLowerCase()
              .includes(word),
          ),
        )
        .slice(0, 9);
      $("search-results").innerHTML =
        results
          .map(
            (entry) =>
              `<button class="search-result" data-search-page="${entry.page}"${entry.event ? ` data-search-event="${entry.event}"` : ""}${entry.path ? ` data-search-path="${entry.path}" data-search-module="${entry.module}"` : ""}>${escape(entry.label)}<small>${escape(entry.description)}</small></button>`,
          )
          .join("") ||
        '<p class="search-no-results">No matching settings. Try \u201craid\u201d, \u201croles\u201d, or \u201creward\u201d.</p>';
      $("search-results").hidden = false;
    }
    async function pollSession() {
      if (!state.authenticated || busy() || state.refreshing || document.hidden)
        return;
      state.refreshing = true;
      try {
        const session = await api("/api/session");
        if (!state.authenticated) return;
        if (!session.authenticated) return showLogin();
        state.csrf = session.csrf_token || state.csrf;
        state.canManageBot = session.can_manage_bot === true;
        updateUser(session.user);
        updateBot(session.bot);
      } catch (_) {
        if (state.authenticated) updateBot({ ...state.bot, online: false });
      } finally {
        state.refreshing = false;
      }
    }
    $("logout").addEventListener("click", async () => {
      if (
        busy() ||
        (anyDirty() &&
          !window.confirm("Discard all unsaved changes and sign out?"))
      )
        return;
      $("logout").disabled = true;
      try {
        await api("/api/logout", { method: "POST", body: {} });
        state.modules = {};
        state.metadata = null;
        state.guildId = "";
        window.location.assign("/");
      } catch (error) {
        showNotice(error.message, "error");
      } finally {
        updateActions();
      }
    });
    $("guild-select").addEventListener("change", () => {
      const guildId = $("guild-select").value;
      if (
        anyDirty() &&
        !window.confirm("Discard all unsaved changes and switch servers?")
      ) {
        $("guild-select").value = state.guildId;
        return;
      }
      closeNavigation();
      loadGuild(guildId);
    });
    document.addEventListener("click", (event) => {
      const page = event.target.closest("[data-page]");
      const action = event.target.closest("[data-action]");
      const tab = event.target.closest("[data-event]");
      const token = event.target.closest("[data-placeholder]");
      const search = event.target.closest("[data-search-page]");
      const webhookAction = event.target.closest("[data-webhook-action]");
      if (page) navigate(page.dataset.page);
      else if (webhookAction) webhooks.action(webhookAction);
      else if (action) handleAction(action);
      else if (tab && !busy()) {
        state.event = tab.dataset.event;
        state.focusedField = "";
        render();
      } else if (token) insertPlaceholder(token.dataset.placeholder);
      else if (search) {
        const path = search.dataset.searchPath;
        const module = search.dataset.searchModule;
        if (search.dataset.searchEvent)
          state.event = search.dataset.searchEvent;
        navigate(search.dataset.searchPage);
        if (path) {
          const target = $(`field-${module}-${path.replaceAll(".", "-")}`);
          target?.scrollIntoView({ behavior: "smooth", block: "center" });
          target?.classList.add("field-highlight");
          target
            ?.querySelector("input, select, textarea, summary")
            ?.focus({ preventScroll: true });
          setTimeout(() => target?.classList.remove("field-highlight"), 2500);
        }
      }
      if (!event.target.closest(".search-wrap"))
        $("search-results").hidden = true;
    });
    $("page-content").addEventListener("input", (event) => {
      const input = event.target;
      if (webhooks.change(input)) return;
      if (input.dataset.colorFor) {
        const target = $(input.dataset.colorFor);
        target.value =
          input.dataset.colorFormat === "integer"
            ? parseInt(input.value.slice(1), 16)
            : input.value;
        changeInput(target);
      } else if (input.hasAttribute("data-filter-options")) {
        const query = input.value.trim().toLowerCase();
        input
          .closest(".multi-options")
          .querySelectorAll(".multi-option")
          .forEach((option) => {
            option.hidden = !option.textContent.toLowerCase().includes(query);
          });
      } else if (input.type !== "checkbox" && input.tagName !== "SELECT")
        changeInput(input);
    });
    $("page-content").addEventListener("change", (event) => {
      const input = event.target;
      if (webhooks.change(input)) return;
      if (input.dataset.postChannel !== undefined) {
        state.posts[Number(input.dataset.postChannel)] = input.value;
        updateActions();
      } else if (input.type === "checkbox" || input.tagName === "SELECT")
        changeInput(input);
    });
    $("page-content").addEventListener("focusin", (event) => {
      if (
        event.target.dataset.module === "welcome" &&
        ["text", "textarea"].includes(event.target.type)
      )
        state.focusedField = event.target.id;
    });
    $("page-content").addEventListener("keydown", (event) => {
      const tab = event.target.closest("[data-event]");
      if (
        !tab ||
        !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key) ||
        busy()
      )
        return;
      event.preventDefault();
      state.event =
        event.key === "Home"
          ? "welcome"
          : event.key === "End"
            ? "leave"
            : state.event === "welcome"
              ? "leave"
              : "welcome";
      render();
      $("tab-" + state.event).focus();
    });
    $("save-button").addEventListener("click", saveSettings);
    $("discard-button").addEventListener("click", () => {
      const module = pages[state.page].module;
      if (!module || busy()) return;
      state.modules[module].draft = clone(state.modules[module].saved);
      if (module === "tickets") {
        state.posts = {};
        state.openTickets.clear();
      }
      clearNotice();
      render();
    });
    $("notice-dismiss").addEventListener("click", clearNotice);
    $("notice-reload").addEventListener("click", async () => {
      const module = pages[state.page].module;
      if (
        !module ||
        busy() ||
        (isDirty(module) &&
          !window.confirm(
            `Discard unsaved ${moduleLabels[module]} edits and load the saved version?`,
          ))
      )
        return;
      state.action = true;
      updateActions();
      try {
        await reloadModule(module);
      } catch (error) {
        showNotice(error.message, "error");
      } finally {
        state.action = false;
        updateActions();
      }
    });
    $("refresh-button").addEventListener("click", () => {
      if (
        anyDirty() &&
        !window.confirm(
          "Discard all unsaved edits and reload this server's settings?",
        )
      )
        return;
      if (state.guildId) loadGuild(state.guildId);
      else loadGuilds();
    });
    $("retry-button").addEventListener("click", loadGuilds);
    $("settings-search").addEventListener("input", searchSettings);
    $("settings-search").addEventListener("focus", searchSettings);
    $("settings-search").addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "Enter") {
        const first = $("search-results").querySelector("button");
        if ($("search-results").hidden || !first) return;
        event.preventDefault();
        if (event.key === "Enter") first.click();
        else first.focus();
      }
    });
    $("search-results").addEventListener("keydown", (event) => {
      const buttons = Array.from(
        $("search-results").querySelectorAll("button"),
      );
      const index = buttons.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        buttons[
          (index + (event.key === "ArrowDown" ? 1 : -1) + buttons.length) %
            buttons.length
        ]?.focus();
      }
    });
    $("mobile-menu").addEventListener("click", () => {
      if ($("sidebar").classList.contains("open")) closeNavigation();
      else openNavigation();
    });
    $("sidebar-backdrop").addEventListener("click", closeNavigation);
    window
      .matchMedia("(max-width: 820px)")
      .addEventListener("change", closeNavigation);
    closeNavigation();
    document.addEventListener("keydown", (event) => {
      if (event.key === "Tab" && $("sidebar").classList.contains("open")) {
        const controls = Array.from(
          $("sidebar").querySelectorAll(
            "a[href], button:not(:disabled), select:not(:disabled)",
          ),
        ).filter((control) => control.getClientRects().length);
        const first = controls[0];
        const last = controls[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
      if (event.key === "Escape") {
        if (!$("search-results").hidden) $("settings-search").focus();
        closeNavigation();
        $("search-results").hidden = true;
      }
      if (
        event.key === "/" &&
        !["INPUT", "TEXTAREA", "SELECT"].includes(
          document.activeElement.tagName,
        ) &&
        state.authenticated
      ) {
        event.preventDefault();
        $("settings-search").focus();
      }
      if (
        (event.ctrlKey || event.metaKey) &&
        event.key === "s" &&
        state.authenticated
      ) {
        event.preventDefault();
        saveSettings();
      }
    });
    window.addEventListener("beforeunload", (event) => {
      if (anyDirty()) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
    setInterval(pollSession, 15000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) pollSession();
    });
    navigation();
    api("/api/session")
      .then(acceptSession)
      .catch((error) => {
        showLogin(
          "We could not reconnect to your dashboard. You can try signing in again.",
        );
        $("login-error").textContent = error.message;
        $("login-error").hidden = false;
      });
  });
})();
