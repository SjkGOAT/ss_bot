import asyncio
import inspect
import logging
import os
import re
import secrets
import sys
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import (
    Flask,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.serving import make_server

from cogs.welcome_settings import (
    PLACEHOLDERS,
    SettingsConflict,
    WelcomeSettingsStore,
    validate_settings,
)

logger = logging.getLogger(__name__)
_GUILD_ID = re.compile(r"[1-9][0-9]{0,19}\Z")


class DashboardError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def create_app(bot=None, store=None, oauth_client=None):
    app = Flask(__name__)
    if os.getenv("SS_DASHBOARD_TRUST_PROXY", "0") == "1":
        app.wsgi_app = ProxyFix(
            app.wsgi_app, x_for=0, x_proto=1, x_host=1, x_port=0, x_prefix=0
        )
    app.config.update(
        SECRET_KEY=os.getenv("SS_DASHBOARD_SECRET") or secrets.token_urlsafe(48),
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
        SESSION_COOKIE_NAME="ss_dashboard",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SS_DASHBOARD_SECURE_COOKIE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    from dashboard.auth import register_auth_routes

    auth = register_auth_routes(app, client=oauth_client)
    try:
        if urlsplit(auth.redirect_uri).scheme.lower() == "https":
            app.config["SESSION_COOKIE_SECURE"] = True
    except ValueError:
        pass
    settings_store = store if store is not None else getattr(bot, "welcome_store", None)
    if settings_store is None:
        settings_store = WelcomeSettingsStore()
    app.extensions["welcome_store"] = settings_store
    app.extensions["discord_bot"] = bot

    def bot_ready():
        try:
            return bot is not None and bot.is_ready() and bot.loop.is_running()
        except (AttributeError, RuntimeError):
            return False

    def on_bot(operation, timeout=10):
        if not bot_ready():
            raise DashboardError(
                "The bot is offline. Start it with python main.py and wait for it to connect.",
                503,
            )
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
                "The bot did not respond in time. The action may have partially completed. "
                "Reload settings and check Discord before retrying.",
                504,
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

    def can_manage_bot(user):
        if not user:
            return False
        if os.getenv("OWNER_ID") == user["id"]:
            return True
        if not bot_ready() or not callable(getattr(bot, "is_owner", None)):
            return False

        async def operation():
            import discord

            return await bot.is_owner(discord.Object(id=int(user["id"])))

        try:
            return on_bot(operation, timeout=3)
        except DashboardError:
            return False

    def session_info():
        status = {"online": False, "name": "SSupport", "avatar_url": None}
        if bot_ready():
            try:
                status = on_bot(bot_info, timeout=3)
            except DashboardError:
                pass
        user = auth.current_user()
        return {
            "authenticated": user is not None,
            "csrf_token": auth.csrf_token() if user else None,
            "user": user,
            "can_manage_bot": can_manage_bot(user),
            "login_url": "/login",
            "bot": status,
        }

    def require_auth(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            user = auth.current_user()
            if user is None:
                raise DashboardError(
                    "Sign in with Discord to manage your servers.", 401
                )
            writing = request.method not in ("GET", "HEAD", "OPTIONS")
            if writing:
                supplied = request.headers.get("X-CSRF-Token", "")
                expected = auth.csrf_token()
                if not expected or not secrets.compare_digest(
                    supplied.encode(), expected.encode()
                ):
                    raise DashboardError(
                        "Your session expired. Refresh the page and try again.", 403
                    )
            guild_id = kwargs.get("guild_id")
            if guild_id is not None:
                if not _GUILD_ID.fullmatch(guild_id):
                    raise DashboardError("Invalid server ID.", 404)
                if guild_id not in auth.admin_guild_ids(force=writing):
                    raise DashboardError(
                        "You need Administrator permission in this server to manage SSupport.",
                        403,
                    )
            g.dashboard_user = user
            g.can_manage_bot = (
                can_manage_bot(user) if function.__name__ == "save_general" else False
            )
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
        response.headers.setdefault(
            "Content-Security-Policy",
            (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' https: data:; connect-src 'self'; base-uri 'self'; "
                "object-src 'none'; frame-ancestors 'none'; form-action 'self'"
            ),
        )
        if (
            request.path.startswith("/api/")
            or request.path
            in {
                "/",
                "/dashboard",
                "/servers",
                "/login",
                "/callback",
            }
            or (request.endpoint or "").startswith("discord_callback")
        ):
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
        if request.path == "/login" and error.code == 503:
            user = auth.current_user()
            return render_template(
                "home.html",
                authenticated=user is not None,
                user=user,
                auth_error=error.description,
            ), 503
        return jsonify(error=error.description), error.code

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        logger.exception("Dashboard request failed")
        from discord import Forbidden
        from discord import HTTPException as DiscordHTTPException

        if isinstance(error, Forbidden):
            return jsonify(
                error="Discord denied this action. Check the bot's channel and role permissions."
            ), 403
        if isinstance(error, DiscordHTTPException):
            return jsonify(
                error="Discord could not complete the request. Check the bot logs and try again."
            ), 502
        return jsonify(error="The request failed. Check the bot logs for details."), 500

    @app.get("/")
    def index():
        errors = {
            "denied": "Discord sign-in was cancelled. You can try again whenever you're ready.",
            "expired": "Your sign-in request expired. Please start again.",
            "configuration": "Discord sign-in needs to be configured. Set DISCORD_CLIENT_SECRET and check DISCORD_REDIRECT_URI in .env.",
            "unavailable": "Discord sign-in is temporarily unavailable. Please try again shortly.",
        }
        user = auth.current_user()
        return render_template(
            "home.html",
            authenticated=user is not None,
            user=user,
            auth_error=errors.get(request.args.get("auth_error")),
        )

    @app.get("/servers")
    def servers():
        user = auth.current_user()
        if user is None:
            return redirect(url_for("discord_login"))
        return render_template("servers.html", user=user)

    @app.get("/terms")
    def terms():
        return render_template("legal.html", policy="terms", user=auth.current_user())

    @app.get("/privacy")
    def privacy():
        return render_template("legal.html", policy="privacy", user=auth.current_user())

    @app.get("/dashboard")
    def dashboard():
        if auth.current_user() is None:
            return redirect(url_for("discord_login"))
        guild_id = request.args.get("guild_id", "")
        if not _GUILD_ID.fullmatch(guild_id) or guild_id not in auth.admin_guild_ids():
            return redirect(url_for("servers"))
        return render_template("index.html")

    @app.get("/ssupport.png")
    def brand_logo():
        return send_file(
            Path(__file__).with_name("ssupport.png"), mimetype="image/png", max_age=3600
        )

    @app.get("/api/session")
    def get_session():
        return jsonify(session_info())

    @app.post("/api/logout")
    @require_auth
    def logout():
        auth.logout()
        return jsonify(authenticated=False, csrf_token=None, user=None)

    @app.get("/api/servers")
    @require_auth
    def get_servers():
        memberships = auth.guilds(force=True)

        async def operation():
            installed = {str(guild.id): guild_info(guild) for guild in bot.guilds}
            result = []
            for membership in memberships:
                info = installed.get(membership["id"])
                result.append(
                    {
                        **membership,
                        "member_count": info["member_count"] if info else None,
                        "bot_installed": info is not None,
                    }
                )
            return sorted(
                result,
                key=lambda item: (
                    not item["can_manage"],
                    not item["bot_installed"],
                    item["name"].casefold(),
                    item["id"],
                ),
            )

        guilds = on_bot(operation)
        return jsonify(
            guilds=guilds,
            user=g.dashboard_user,
            csrf_token=auth.csrf_token(),
            bot=on_bot(bot_info, timeout=3),
        )

    @app.get("/api/guilds")
    @require_auth
    def get_guilds():
        allowed = auth.admin_guild_ids(force=True)

        async def operation():
            return sorted(
                (guild_info(guild) for guild in bot.guilds if str(guild.id) in allowed),
                key=lambda item: item["name"].casefold(),
            )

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
                channels.append(
                    {
                        "id": str(channel.id),
                        "name": channel.name,
                        "category": channel.category.name if channel.category else None,
                        "can_send": bool(
                            permissions
                            and permissions.view_channel
                            and permissions.send_messages
                        ),
                    }
                )
            roles = []
            for role in reversed(guild.roles):
                if role.is_default():
                    continue
                roles.append(
                    {
                        "id": str(role.id),
                        "name": role.name,
                        "color": f"#{role.color.value:06x}",
                        "assignable": bool(
                            member
                            and member.guild_permissions.manage_roles
                            and not role.managed
                            and role < member.top_role
                            and not role.permissions.administrator
                        ),
                    }
                )
            categories = [
                {"id": str(category.id), "name": category.name}
                for category in getattr(guild, "categories", [])
            ]
            return {
                "guild": guild_info(guild),
                "channels": channels,
                "roles": roles,
                "categories": categories,
            }

        metadata = on_bot(operation)
        return jsonify(
            **metadata, settings=settings_store.get(guild_id), placeholders=PLACEHOLDERS
        )

    @app.put("/api/guilds/<guild_id>/settings")
    @require_auth
    def save_settings(guild_id):
        data = json_body()
        if not isinstance(data.get("revision"), str) or not data["revision"]:
            raise DashboardError(
                "A settings revision is required. Reload this server and try again."
            )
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
        saved = settings_store.save(
            guild_id, candidate, expected_revision=data["revision"]
        )
        return jsonify(
            settings=saved, message="Settings saved. The bot will use them immediately."
        )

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

    from dashboard.general import register_general_routes
    from dashboard.security import register_security_routes
    from dashboard.tickets import register_ticket_routes
    from dashboard.webhooks import register_webhook_routes

    route_options = {
        "on_bot": on_bot,
        "guild_for": guild_for,
        "require_auth": require_auth,
        "json_body": json_body,
    }
    register_general_routes(app, **route_options)
    register_security_routes(app, **route_options)
    register_ticket_routes(app, **route_options)
    register_webhook_routes(app, **route_options)
    return app


class DashboardServer:
    def __init__(self, app, host, port):
        self.server = make_server(host, port, app, threaded=True)
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="ss-dashboard", daemon=True
        )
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
    callback = urlsplit(app.extensions["discord_oauth"].redirect_uri)
    logger.warning(
        "Dashboard available at %s://%s (listening on %s:%s)",
        callback.scheme,
        callback.netloc,
        host,
        port,
    )
    return server


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(level=logging.INFO)
    application = create_app()
    logger.warning(
        "Standalone dashboard: start python main.py for live Discord server controls."
    )
    host = os.getenv("SS_DASHBOARD_HOST", "127.0.0.1")
    port = int(os.getenv("SS_DASHBOARD_PORT", "5000"))
    server = DashboardServer(application, host, port)
    logger.warning("Dashboard available at http://%s:%s", host, port)
    try:
        server.thread.join()
    except KeyboardInterrupt:
        server.shutdown()
