window.SSupportWebhooks = function ({ api, context, escape, notice, performAction, refreshActions }) {
  const blank = () => ({
    items: [], channels: [], loaded: false, loading: false, error: "",
    selected: "", url: "", channel: "", name: "", content: "", username: "",
    avatar_url: "", tts: false, silent: false, embeds: [], json: "", sentUrl: "",
  });
  let state = blank();
  let generation = 0;
  const $ = (id) => document.getElementById(id);
  const path = () => `/api/guilds/${encodeURIComponent(context().guildId)}/webhooks`;
  const active = () => context().page === "webhooks" && $("webhook-composer");
  const imageUrl = (value) => {
    try { const url = new URL(value); return url.protocol === "https:" ? url.href : ""; }
    catch (_) { return ""; }
  };
  const text = (value) => escape(String(value || ""));
  function field(id, label, value, { type = "text", max, area = false, attrs = "", help = "" } = {}) {
    const attributes = `id="${id}" ${max ? `maxlength="${max}"` : ""} ${attrs}`;
    return `<div class="field"><label for="${id}">${label}</label>${area
      ? `<textarea ${attributes} rows="3">${text(value)}</textarea>`
      : `<input ${attributes} type="${type}" value="${text(value)}"/>`}${help ? `<p class="field-help">${help}</p>` : ""}</div>`;
  }
  function embedField(index, key, label, options = {}) {
    const parts = key.split(".");
    const value = parts.reduce((item, part) => item?.[part], state.embeds[index]);
    return field(`webhook-embed-${index}-${key.replaceAll(".", "-")}`, label, value, {
      ...options, attrs: `data-webhook-embed="${index}" data-webhook-key="${key}"`,
    });
  }
  function renderEmbed(embed, index) {
    return `<section class="panel webhook-embed-editor"><div class="panel-header"><h2>Embed ${index + 1}</h2><button class="text-button danger-text" data-webhook-action="remove-embed" data-index="${index}" aria-label="Remove embed ${index + 1}">Remove</button></div><div class="panel-body">
      ${embedField(index, "title", "Title", { max: 256 })}
      ${embedField(index, "description", "Description", { max: 4096, area: true })}
      <div class="webhook-grid">${embedField(index, "url", "Title link", { type: "url" })}${field(`webhook-color-${index}`, "Accent color", `#${(embed.color ?? 5793266).toString(16).padStart(6, "0")}`, { type: "color", attrs: `data-webhook-embed="${index}" data-webhook-key="color"` })}</div>
      <details class="webhook-details"><summary>Author, images & footer</summary>
        ${embedField(index, "author.name", "Author name", { max: 256 })}
        <div class="webhook-grid">${embedField(index, "author.url", "Author link", { type: "url" })}${embedField(index, "author.icon_url", "Author icon URL", { type: "url" })}</div>
        <div class="webhook-grid">${embedField(index, "thumbnail.url", "Thumbnail URL", { type: "url" })}${embedField(index, "image.url", "Image URL", { type: "url" })}</div>
        ${embedField(index, "footer.text", "Footer text", { max: 2048 })}
        ${embedField(index, "footer.icon_url", "Footer icon URL", { type: "url" })}
        ${embedField(index, "timestamp", "Timestamp (ISO 8601)", { help: "Example: 2026-12-07T12:00:00+05:30" })}
      </details>
      <div class="webhook-fields">${(embed.fields || []).map((item, fieldIndex) => `<div class="webhook-field-editor">
        ${embedField(index, `fields.${fieldIndex}.name`, `Field ${fieldIndex + 1} name`, { max: 256 })}
        ${embedField(index, `fields.${fieldIndex}.value`, "Value", { max: 1024, area: true })}
        <div class="webhook-toolbar"><label><input type="checkbox" data-webhook-embed="${index}" data-webhook-key="fields.${fieldIndex}.inline"${item.inline ? " checked" : ""}/> Inline field</label><button class="text-button" data-webhook-action="remove-field" data-index="${index}" data-field-index="${fieldIndex}">Remove field</button></div>
      </div>`).join("")}</div>
      <div class="webhook-toolbar"><button class="text-button" data-webhook-action="add-field" data-index="${index}"${(embed.fields || []).length >= 25 ? " data-page-unavailable disabled" : ""}>Add field</button><span class="field-help">${(embed.fields || []).length} / 25 fields</span></div>
    </div></section>`;
  }
  function render() {
    return `<div id="webhook-composer" class="webhook-layout"><div class="form-stack">
      <section class="panel"><div class="panel-header"><div><h2>Webhook destination</h2><p>Choose a webhook in this server or paste your own Discord webhook URL.</p></div><button class="text-button" data-webhook-action="refresh">Refresh</button></div><div class="panel-body">
        ${state.error ? `<p class="inline-error" role="alert">${text(state.error)}</p>` : ""}
        <div class="field"><label for="webhook-select">Server webhook</label><select id="webhook-select"><option value="">${state.loading ? "Loading webhooks…" : "Choose a webhook"}</option>${state.items.map((hook) => `<option value="${text(hook.id)}"${state.selected === hook.id ? " selected" : ""}>${text(hook.name)} · #${text(state.channels.find((channel) => channel.id === hook.channel_id)?.name || hook.channel_id)}</option>`).join("")}</select></div>
        ${field("webhook-url", "Custom webhook URL", state.url, { type: "password", attrs: 'autocomplete="off" spellcheck="false" data-webhook-value="url"', help: "Uses this URL instead of the selected webhook. It must belong to this server. Kept only in this open page." })}
        <details class="webhook-details"><summary>Create a webhook</summary>
          <div class="field"><label for="webhook-create-channel">Channel</label><select id="webhook-create-channel" data-webhook-value="channel"><option value="">Choose a channel</option>${state.channels.filter((channel) => channel.can_manage_webhooks).map((channel) => `<option value="${text(channel.id)}"${state.channel === channel.id ? " selected" : ""}># ${text(channel.name)}</option>`).join("")}</select><p class="field-help">The bot needs View Channel and Manage Webhooks in the destination channel.</p></div>
          ${field("webhook-create-name", "Webhook name", state.name, { max: 80, attrs: 'data-webhook-value="name"' })}
          <div class="webhook-toolbar"><button class="button secondary" data-webhook-action="create">Create webhook</button></div>
        </details>
      </div></section>
      <section class="panel"><div class="panel-header"><div><h2>Message</h2><p>Customize the name and avatar for this message.</p></div></div><div class="panel-body">
        <div class="webhook-grid">${field("webhook-username", "Display name (optional)", state.username, { max: 80, attrs: 'data-webhook-value="username"' })}${field("webhook-avatar-url", "Avatar URL (optional)", state.avatar_url, { type: "url", attrs: 'data-webhook-value="avatar_url"' })}</div>
        ${field("webhook-content", "Message content", state.content, { area: true, max: 2000, attrs: 'data-webhook-value="content"', help: "Discord Markdown and custom emoji markup are supported. Mentions send without notifications." })}
        <div class="webhook-toolbar"><label><input id="webhook-tts" type="checkbox" data-webhook-value="tts"${state.tts ? " checked" : ""}/> Text to speech</label><label><input id="webhook-silent" type="checkbox" data-webhook-value="silent"${state.silent ? " checked" : ""}/> Suppress notifications</label></div>
      </div></section>
      ${state.embeds.map(renderEmbed).join("")}
      <div class="webhook-toolbar"><button class="button secondary" data-webhook-action="add-embed"${state.embeds.length >= 10 ? " data-page-unavailable disabled" : ""}>Add embed</button><span class="field-help">${state.embeds.length} / 10 embeds · 6,000 total embed characters</span></div>
      <section class="panel"><div class="panel-header"><div><h2>Message JSON</h2><p>Import a Discord message payload or export your draft to copy and reuse.</p></div></div><div class="panel-body">
        ${field("webhook-json", "JSON payload", state.json, { area: true, attrs: 'data-webhook-value="json" spellcheck="false"', help: "Export includes your message and embeds. Your webhook URL stays private." })}
        <div class="webhook-toolbar"><button class="button secondary" data-webhook-action="import">Import JSON</button><button class="text-button" data-webhook-action="export">Export JSON</button></div>
      </div></section>
    </div><aside class="preview-aside"><div class="preview-label">LIVE PREVIEW<span class="badge">WEBHOOK</span></div><div id="webhook-preview" class="discord-preview" aria-label="Webhook message preview"></div><p class="preview-caption">An approximate preview. Discord renders Markdown and custom emojis when sent.</p><button class="button primary preview-test" data-webhook-action="send">Send to Discord</button><p class="field-help">Sends the current draft immediately. Each send creates a new message.</p><p id="webhook-send-result" role="status"></p></aside></div>`;
  }
  function payload() {
    const clean = (value) => {
      if (Array.isArray(value)) return value.map(clean);
      if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, clean(item)]).filter(([, item]) => item !== "" && item !== undefined && !(item && typeof item === "object" && !Object.keys(item).length)));
      return value;
    };
    return clean({ content: state.content, username: state.username, avatar_url: state.avatar_url, tts: state.tts, silent: state.silent, embeds: state.embeds });
  }
  function preview() {
    if (!active()) return;
    const selected = state.items.find((hook) => hook.id === state.selected);
    const name = state.username || selected?.name || "Your webhook";
    const channel = state.channels.find((item) => item.id === selected?.channel_id);
    const image = (url, css, alt = "") => imageUrl(url) ? `<img src="${text(imageUrl(url))}" class="${css}" alt="${alt}" loading="lazy" referrerpolicy="no-referrer"/>` : "";
    const markdown = (value) => text(value).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
    $("webhook-preview").innerHTML = `<div class="preview-channel"># ${text(channel?.name || "webhook-channel")}</div><div class="preview-message"><div class="avatar preview-avatar">${image(state.avatar_url || selected?.avatar_url, "webhook-avatar") || text(name.slice(0, 1))}</div><div class="preview-message-body"><div class="preview-author"><strong>${text(name)}</strong><span class="app-label">APP</span><time>Now</time></div><div class="preview-content">${markdown(state.content)}</div>${state.embeds.map((embed) => `<div class="preview-embed" style="border-left-color:#${(Number(embed.color) || 0).toString(16).padStart(6, "0").slice(-6)}">
      ${image(embed.thumbnail?.url, "preview-thumbnail")}
      ${embed.author?.name ? `<div class="embed-author">${image(embed.author.icon_url, "webhook-inline-icon")}${text(embed.author.name)}</div>` : ""}
      ${embed.title ? `<h3>${imageUrl(embed.url) ? `<a href="${text(imageUrl(embed.url))}" target="_blank" rel="noopener noreferrer">${text(embed.title)}</a>` : text(embed.title)}</h3>` : ""}
      <div class="embed-description">${markdown(embed.description)}</div>
      <div class="webhook-preview-fields">${(embed.fields || []).map((item) => `<div class="webhook-preview-field${item.inline ? " inline" : ""}"><strong>${text(item.name)}</strong><div>${markdown(item.value)}</div></div>`).join("")}</div>
      ${image(embed.image?.url, "preview-image", "Embed image")}
      <div class="embed-footer">${image(embed.footer?.icon_url, "webhook-inline-icon")}${text(embed.footer?.text)}${embed.timestamp ? ` · ${text(embed.timestamp)}` : ""}</div>
    </div>`).join("")}</div></div>`;
    $("webhook-preview").querySelectorAll("img").forEach((item) => item.addEventListener("error", () => { item.hidden = true; }));
    $("webhook-send-result").innerHTML = state.sentUrl ? `<a href="${text(state.sentUrl)}" target="_blank" rel="noopener noreferrer">View sent message in Discord</a>` : "";
  }
  function redraw() {
    if (!active()) return;
    $("page-content").innerHTML = render();
    preview();
    refreshActions();
  }
  function change(input) {
    if (!active()) return false;
    const key = input.dataset.webhookValue;
    if (key) state[key] = input.type === "checkbox" ? input.checked : input.value;
    else if (input.id === "webhook-select") state.selected = input.value;
    else if (input.dataset.webhookEmbed !== undefined) {
      const keys = input.dataset.webhookKey.split(".");
      const last = keys.pop();
      let target = state.embeds[Number(input.dataset.webhookEmbed)];
      for (const part of keys) target = target[part] ??= {};
      target[last] = input.type === "checkbox" ? input.checked : input.type === "color" ? parseInt(input.value.slice(1), 16) : input.value;
    } else return false;
    preview();
    return true;
  }
  async function load() {
    if (state.loading) return;
    const current = generation;
    state.loading = true;
    redraw();
    try {
      const result = await api(path());
      if (current !== generation) return;
      state.items = result.webhooks || [];
      state.channels = result.channels || [];
      state.loaded = true;
      state.error = "";
    } catch (error) {
      if (current === generation) state.error = error.message;
    } finally {
      if (current === generation) { state.loading = false; redraw(); }
    }
  }
  function importPayload() {
    let value;
    try { value = JSON.parse(state.json); }
    catch (_) { throw new Error("Enter valid message JSON before importing."); }
    const object = (item) => item && typeof item === "object" && !Array.isArray(item);
    const allowed = ["content", "username", "avatar_url", "tts", "silent", "embeds"];
    if (!object(value) || Object.keys(value).some((key) => !allowed.includes(key))) throw new Error("Use a message object with content, embeds, username, avatar_url, tts or silent.");
    for (const key of ["content", "username", "avatar_url"]) if (value[key] !== undefined && typeof value[key] !== "string") throw new Error(`${key} must be text.`);
    for (const key of ["tts", "silent"]) if (value[key] !== undefined && typeof value[key] !== "boolean") throw new Error(`${key} must be true or false.`);
    if (value.embeds !== undefined && (!Array.isArray(value.embeds) || value.embeds.length > 10)) throw new Error("Provide an array of up to 10 embeds.");
    const keys = ["title", "description", "url", "color", "timestamp", "author", "footer", "image", "thumbnail", "fields", "type"];
    for (const embed of value.embeds || []) {
      if (!object(embed) || Object.keys(embed).some((key) => !keys.includes(key))) throw new Error("An embed contains unsupported properties.");
      if (embed.type !== undefined && embed.type !== "rich") throw new Error("Only rich embeds can be imported.");
      for (const key of ["title", "description", "url", "timestamp"]) if (embed[key] !== undefined && typeof embed[key] !== "string") throw new Error(`Embed ${key} must be text.`);
      if (embed.color !== undefined && (!Number.isInteger(embed.color) || embed.color < 0 || embed.color > 16777215)) throw new Error("Embed color must be an integer from 0 to 16777215.");
      for (const [key, required, allowed] of [
        ["author", "name", ["name", "url", "icon_url"]],
        ["footer", "text", ["text", "icon_url"]],
        ["image", "url", ["url"]],
        ["thumbnail", "url", ["url"]],
      ]) {
        const item = embed[key];
        if (item !== undefined && (!object(item) || typeof item[required] !== "string" || Object.entries(item).some(([property, content]) => !allowed.includes(property) || typeof content !== "string"))) throw new Error(`Embed ${key} needs ${required} and supported text properties.`);
      }
      if (embed.fields !== undefined && (!Array.isArray(embed.fields) || embed.fields.length > 25 || embed.fields.some((item) => !object(item) || Object.keys(item).some((key) => !["name", "value", "inline"].includes(key)) || typeof item.name !== "string" || typeof item.value !== "string" || (item.inline !== undefined && typeof item.inline !== "boolean")))) throw new Error("Embed fields need text names and values, with up to 25 fields per embed.");
    }
    Object.assign(state, { content: "", username: "", avatar_url: "", tts: false, silent: false, embeds: [] }, value);
  }
  async function action(button) {
    if (context().busy) return;
    const index = Number(button.dataset.index);
    try {
      switch (button.dataset.webhookAction) {
        case "refresh": await load(); return;
        case "add-embed": if (state.embeds.length < 10) state.embeds.push({ title: "", description: "", color: 5793266 }); break;
        case "remove-embed": state.embeds.splice(index, 1); break;
        case "add-field": { const fields = state.embeds[index].fields ??= []; if (fields.length < 25) fields.push({ name: "", value: "", inline: false }); break; }
        case "remove-field": state.embeds[index].fields.splice(Number(button.dataset.fieldIndex), 1); break;
        case "export": state.json = JSON.stringify(payload(), null, 2); break;
        case "import": importPayload(); break;
        case "create":
          if (!state.channel || !state.name.trim()) throw new Error("Choose a channel and enter a webhook name.");
          await performAction(async () => {
            const result = await api(path(), { method: "POST", body: { channel_id: state.channel, name: state.name.trim() } });
            state.items.push(result.webhook);
            state.selected = result.webhook.id;
            state.url = "";
            redraw();
            return result;
          }, "Webhook created.");
          return;
        case "send":
          if (!state.url.trim() && !state.selected) throw new Error("Choose a webhook or paste your webhook URL.");
          if (!state.content.trim() && !state.embeds.length) throw new Error("Add message content or an embed before sending.");
          await performAction(async () => {
            const result = await api(`${path()}/send`, { method: "POST", body: { ...payload(), ...(state.url.trim() ? { webhook_url: state.url.trim() } : { webhook_id: state.selected }) } });
            state.sentUrl = /^https:\/\/discord\.com\/channels\/[0-9]+\/[0-9]+\/[0-9]+$/.test(result.message_url || "") ? result.message_url : "";
            preview();
            return result;
          }, "Message sent to Discord.");
          return;
      }
      redraw();
    } catch (error) { notice(error.message, "error"); }
  }
  return {
    render, preview, change, action,
    enter() { if (!state.loaded && !state.loading) load(); },
    reset() { generation += 1; state = blank(); },
    isDirty() { return Boolean(state.content || state.embeds.length || state.username || state.avatar_url || state.json || state.url); },
    updateActions(locked) {
      if (!active()) return;
      for (const button of document.querySelectorAll("[data-webhook-action]")) {
        if (["send", "create", "refresh"].includes(button.dataset.webhookAction)) button.disabled = locked || !context().online || state.loading;
      }
    },
  };
};
