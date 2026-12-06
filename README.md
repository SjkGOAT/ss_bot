# SSupport

A Discord bot with a local dashboard for server security, member messages, support tickets, economy, and message counting.

## Run

1. Create a Python virtual environment and install `requirements.txt`.
2. Create `.env` in the project root and set `DISCORD_TOKEN`.
3. Set `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, and `DISCORD_REDIRECT_URI` in `.env`. The default client ID is `1485587541129429052` and the default callback is `http://localhost:5000/callback`. Register that exact callback in the application's OAuth2 settings in the Discord Developer Portal.
4. Enable Server Members and Message Content privileged intents for the bot in the Discord Developer Portal.
5. Run `python main.py`, open `http://localhost:5000`, and choose **Log in with Discord**. Sign-in opens the server picker. All your Discord servers appear; choose **Manage** for an installed server where you have Administrator permission, or **Invite bot** for an eligible server where SSupport is absent. Other servers are marked as requiring Administrator permission.

Dashboard login uses Discord OAuth with `identify` and `guilds` scopes. No dashboard access token is needed. Only servers shared by the signed-in administrator and the bot are shown, and every server API enforces access again. OAuth access and refresh tokens remain on the server. Signing out revokes the Discord session; restarting the dashboard signs users out.

The public homepage is `/`; the server picker is `/servers`; selected server controls use `/dashboard?guild_id=SERVER_ID`. The homepage includes the supplied Discord invitation link. Terms of Service and Privacy Policy are public at `/terms` and `/privacy`. The supplied `dashboard/ssupport.png` provides the logo and favicon. When exposing the dashboard remotely, use HTTPS and provide a stable random `SS_DASHBOARD_SECRET`. HTTPS callback URLs automatically enable secure session cookies; `SS_DASHBOARD_SECURE_COOKIE=1` can also enable them explicitly. Set `DISCORD_REDIRECT_URI` to the public callback URL, including any custom callback path, and register the same URL with Discord. Open the dashboard using that same hostname; `/login` redirects to the configured origin when necessary.

If one reverse proxy terminates HTTPS, set `SS_DASHBOARD_TRUST_PROXY=1` so the dashboard recognizes the public scheme and hostname. This trusts exactly one `X-Forwarded-Proto` and `X-Forwarded-Host` hop; the proxy must overwrite these headers, and the dashboard backend must only be reachable through that trusted proxy. The default is `0`, which ignores forwarded headers. Forwarded client addresses, ports, and URL prefixes are never trusted.

## Dashboard settings

- **Security:** a dedicated setup and repair page creates protection roles and logging, checks permissions and intents, and lists quarantined or pending members with release/verification controls. Additional pages configure anti-nuke actions and thresholds, bot/webhook protection, raid detection and manual holds, spam and content filters, verification, logging, trust lists, and exemptions.
- **Welcome and goodbye:** independent messages, embeds, destinations, automatic deletion, mentions, bot exclusions, welcome DMs, and join roles. Previews use sample member data; test messages use saved settings.
- **Tickets:** create, edit, remove, and publish panels, configure staff and notification roles, categories, buttons, channel naming, opening limits, close requests, and transcript retention. Browse, download, and delete private transcript archives, or manually export an active ticket.
- **Economy:** starting balances, daily rewards and streaks, work rewards, cooldowns, transaction limits, and earning controls.
- **General:** per-server command prefixes, message counting, and channel/role exclusions. Bot owners can also change the bot activity, which is shared across every server.

Select a server before editing. Save applies settings to the running bot without a restart. Conflicting edits from another session or Discord command require reloading before saving again. Light, dark, and system themes are remembered in the browser.

Security setup creates protection roles and configures channel permission overwrites. The bot needs suitable Discord permissions and a role above the members and roles it manages. Disabling security keeps existing quarantine restrictions until members are released. Disabling verification attempts to release pending verification gates and reports incomplete work.

Ticket category, naming, and opening messages determine newly created tickets. Staff role changes also synchronize access to existing active tickets; permission failures are reported and can be retried by refreshing the panel. Editing a panel updates its posted message when possible; the dashboard reports refresh failures. Removing a panel preserves existing ticket records and their settings. Economy starting balance changes affect new accounts and preserve existing balances.

Automatic ticket transcripts are enabled by default per panel and saved before channel deletion. Export failure or incomplete history stops closure so the conversation remains available. The private HTML archive contains message text, authors, timestamps, embeds, and attachment links; attachment bytes, deleted messages, edit history, reactions, and thread conversations are not backed up. Exports are bounded to 5,000 messages and 10 MiB. Archives expire after their panel's configured 1–365 days (30 days by default), fixed at export time, and can be deleted sooner by authorized administrators. Scheduled and archive-access cleanup remove expired copies; downloaded files and host backups remain outside that cleanup. Disabling automatic transcripts affects future exports and does not remove existing archives.

The published policies describe this implementation's actual data handling, including local JSON records, in-memory OAuth sessions, functional browser storage, and operator-assisted privacy requests. They do not invent an operator company, support address, automatic deletion of all records, or a governing jurisdiction. The hosting operator should keep them current with deployment practices and provide an appropriate contact channel to server administrators.

Discord IDs remain strings in dashboard requests to preserve their precision. Configuration and runtime records are stored in JSON files under `configs/` and `data/`; do not commit those directories or `.env`.

## Checks

Run the Python regression suite with:

```powershell
python -m unittest discover -v
```

Optional formatting and syntax checks:

```powershell
python -m pip install ruff
python -m ruff check . --select E9,F,I
python -m ruff format --check .
node --check dashboard/static/dashboard.js
```

Optional browser regression checks run against simulated Discord API responses and do not contact a live server:

```powershell
python -m pip install playwright
python -m playwright install chromium
$env:SS_RUN_BROWSER_TESTS = "1"
python -m unittest tests.test_dashboard_ui -v
```
