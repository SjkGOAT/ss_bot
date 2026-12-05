import asyncio
from collections import defaultdict, deque
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import timedelta
from functools import wraps
import inspect
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask, jsonify, render_template, request, session
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

from cogs.welcome_settings import PLACEHOLDERS, SettingsConflict, WelcomeSettingsStore, validate_settings

logger = logging.getLogger(__name__)
_GUILD_ID = re.compile(r"[1-9][0-9]{0,19}\Z")

class DashboardError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status

def create_app(bot=None, store=None, access_token=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.getenv("SS_DASHBOARD_SECRET") or secrets.token_urlsafe(48),
        MAX_CONTENT_LENGTH=262144,
        SESSION_COOKIE_NAME="ss_dashboard",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.getenv("SS_DASHBOARD_SECURE_COOKIE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    token = access_token or os.getenv("SS_DASHBOARD_TOKEN")
    if not token:
        token = secrets.token_urlsafe(32)
        logger.warning("Dashboard operator access token: %s", token)
    if not isinstance(token, str) or not token.strip():
        raise ValueError("The dashboard access token must be a nonempty string.")
    settings_store = store if store is not None else getattr(bot, "welcome_store", None)
    if settings_store is None:
        settings_store = WelcomeSettingsStore()
    app.extensions["welcome_store"] = settings_store
    app.extensions["discord_bot"] = bot
    failures = defaultdict(deque)
    failures_lock = threading.Lock()

    def bot_ready():
        try:
            return bot is not None and bot.is_ready() and bot.loop.is_running()
        except (AttributeError, RuntimeError):
            return False

    def on_bot(operation, timeout=10):
        if not bot_ready():
            raise DashboardError("The bot is offline. Start it with python main.py and wait for it to connect.", 503)
        coroutine = operation()
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, bot.loop)
        except (RuntimeError, AttributeError):
            coroutine.close()
            raise DashboardError("The bot is reconnecting. Try again shortly.", 503)
        try:
            return future.result(timeout=timeout)
        except FutureTimeout:
            future.cancel()
            raise DashboardError(
                "The bot did not respond in time. For test messages, check the channel before retrying.", 504
            )

    def guild_for(guild_id):
        if not _GUILD_ID.fullmatch(guild_id):
            raise DashboardError("Invalid server ID.", 404)
        guild = bot.get_guild(int(guild_id))
        if guild is None:
            raise DashboardError("The bot is not connected to that server.", 404)
        return guild

    def image_url(value):
        return str(value.url) if value is not None else None

    def guild_info(guild):
        return {
            "id": str(guild.id),
            "name": guild.name,
            "icon_url": image_url(guild.icon),
            "member_count": guild.member_count or 0,
        }

    async def bot_info():
        user = bot.user
        return {
            "online": True,
            "name": user.name if user else "SSupport",
            "avatar_url": image_url(user.display_avatar) if user else None,
        }

    def session_info():
        status = {"online": False, "name": "SSupport", "avatar_url": None}
        if bot_ready():
            try:
                status = on_bot(bot_info, timeout=3)
            except DashboardError:
                pass
        authenticated = session.get("authenticated") is True
        return {
            "authenticated": authenticated,
            "csrf_token": session.get("csrf_token") if authenticated else None,
            "bot": status,
        }

    def require_auth(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if session.get("authenticated") is not True:
                raise DashboardError("Sign in to manage your servers.", 401)
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                supplied = request.headers.get("X-CSRF-Token", "")
                expected = session.get("csrf_token", "")
                if not expected or not secrets.compare_digest(supplied.encode(), expected.encode()):
                    raise DashboardError("Your session expired. Refresh the page and try again.", 403)
            return function(*args, **kwargs)

        return wrapped

    def json_body():
        if not request.is_json:
            raise DashboardError("Send a JSON request body.", 415)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise DashboardError("The request body must be a JSON object.")
        return data

    @app.before_request
    def check_origin():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        origin = request.headers.get("Origin")
        if origin:
            supplied = urlsplit(origin)
            target = urlsplit(request.host_url)
            if (supplied.scheme, supplied.netloc) != (target.scheme, target.netloc):
                raise DashboardError("Cross-origin requests are not allowed.", 403)
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise DashboardError("Cross-site requests are not allowed.", 403)

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' https: data:; connect-src 'self'; base-uri 'self'; "
            "object-src 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.path.startswith("/api/") or request.path == "/":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(DashboardError)
    def handle_dashboard_error(error):
        return jsonify(error=str(error)), error.status

    @app.errorhandler(SettingsConflict)
    def handle_conflict(error):
        return jsonify(error=str(error)), 409

    @app.errorhandler(ValueError)
    def handle_validation_error(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        logger.exception("Dashboard request failed")
        from discord import Forbidden, HTTPException as DiscordHTTPException

        if isinstance(error, Forbidden):
            return jsonify(error="Discord denied this action. Check the bot's channel and role permissions."), 403
        if isinstance(error, DiscordHTTPException):
            return jsonify(error="Discord could not complete the request. Check the bot logs and try again."), 502
        return jsonify(error="The request failed. Check the bot logs for details."), 500

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/session")
    def get_session():
        return jsonify(session_info())

    @app.post("/api/login")
    def login():
        data = json_body()
        supplied = data.get("token")
        address = request.remote_addr or "local"
        now = time.monotonic()
        with failures_lock:
            for key in list(failures):
                while failures[key] and now - failures[key][0] > 60:
                    failures[key].popleft()
                if not failures[key]:
                    del failures[key]
            if len(failures[address]) >= 8:
                response = jsonify(error="Too many sign-in attempts. Wait a minute and try again.")
                response.headers["Retry-After"] = "60"
                return response, 429
            valid = isinstance(supplied, str) and len(supplied) <= 512
            if not valid or not secrets.compare_digest(supplied.encode(), token.encode()):
                failures[address].append(now)
                raise DashboardError("The access token is incorrect.", 401)
            failures.pop(address, None)
        session.clear()
        session.permanent = True
        session["authenticated"] = True
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify(session_info())

    @app.post("/api/logout")
    @require_auth
    def logout():
        session.clear()
        return jsonify(authenticated=False, csrf_token=None)

    @app.get("/api/guilds")
    @require_auth
    def get_guilds():
        async def operation():
            return sorted((guild_info(guild) for guild in bot.guilds), key=lambda item: item["name"].casefold())

        return jsonify(guilds=on_bot(operation))

    @app.get("/api/guilds/<guild_id>/settings")
    @require_auth
    def get_settings(guild_id):
        async def operation():
            guild = guild_for(guild_id)
            member = guild.me
            channels = []
            for channel in guild.text_channels:
                permissions = channel.permissions_for(member) if member else None
                channels.append({
                    "id": str(channel.id),
                    "name": channel.name,
                    "category": channel.category.name if channel.category else None,
                    "can_send": bool(permissions and permissions.view_channel and permissions.send_messages),
                })
            roles = []
            for role in reversed(guild.roles):
                if role.is_default():
                    continue
                roles.append({
                    "id": str(role.id),
                    "name": role.name,
                    "color": f"#{role.color.value:06x}",
                    "assignable": bool(
                        member and member.guild_permissions.manage_roles and not role.managed
                        and role < member.top_role and not role.permissions.administrator
                    ),
                })
            return {"guild": guild_info(guild), "channels": channels, "roles": roles}

        metadata = on_bot(operation)
        return jsonify(**metadata, settings=settings_store.get(guild_id), placeholders=PLACEHOLDERS)

    @app.put("/api/guilds/<guild_id>/settings")
    @require_auth
    def save_settings(guild_id):
        data = json_body()
        if not isinstance(data.get("revision"), str) or not data["revision"]:
            raise DashboardError("A settings revision is required. Reload this server and try again.")
        candidate = validate_settings(data.get("settings"))

        async def operation():
            guild = guild_for(guild_id)
            cog = bot.get_cog("JoinLeave")
            if cog is None:
                raise DashboardError("The welcome and leave cog is not loaded.", 503)
            for event in ("welcome", "leave"):
                options = candidate[event]
                if options["enabled"]:
                    result = cog.validate_delivery(guild, event, options)
                    if inspect.isawaitable(result):
                        await result

        on_bot(operation)
        saved = settings_store.save(guild_id, candidate, expected_revision=data["revision"])
        return jsonify(settings=saved, message="Settings saved. The bot will use them immediately.")

    @app.post("/api/guilds/<guild_id>/test")
    @require_auth
    def test_message(guild_id):
        data = json_body()
        event = data.get("event")
        if event not in ("welcome", "leave"):
            raise DashboardError("Choose either welcome or leave for the test message.")

        async def operation():
            guild = guild_for(guild_id)
            cog = bot.get_cog("JoinLeave")
            if cog is None:
                raise DashboardError("The welcome and leave cog is not loaded.", 503)
            message = await cog.send_test(guild, event)
            return {
                "message": "Test message sent using your saved settings.",
                "message_url": getattr(message, "jump_url", None),
            }

        return jsonify(on_bot(operation, timeout=20))

    return app

class DashboardServer:

    def __init__(self, app, host, port):
        self.server = make_server(host, port, app, threaded=True)
        self.thread = threading.Thread(target=self.server.serve_forever, name="ss-dashboard", daemon=True)
        self.thread.start()

    def shutdown(self):
        self.server.shutdown()
        self.server.server_close()
        if self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

def start_dashboard(bot, store=None):
    host = os.getenv("SS_DASHBOARD_HOST", "127.0.0.1")
    port = int(os.getenv("SS_DASHBOARD_PORT", "5000"))
    app = create_app(bot=bot, store=store)
    server = DashboardServer(app, host, port)
    logger.warning("Dashboard available at http://%s:%s", host, port)
    return server

if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    application = create_app()
    logger.warning("Standalone dashboard: start python main.py for live Discord server controls.")
    host = os.getenv("SS_DASHBOARD_HOST", "127.0.0.1")
    port = int(os.getenv("SS_DASHBOARD_PORT", "5000"))
    server = DashboardServer(application, host, port)
    logger.warning("Dashboard available at http://%s:%s", host, port)
    try:
        server.thread.join()
    except KeyboardInterrupt:
        server.shutdown()
