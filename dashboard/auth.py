import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import redirect, request, session
from werkzeug.exceptions import BadGateway, ServiceUnavailable, Unauthorized

DEFAULT_CLIENT_ID = "1485587541129429052"
DEFAULT_REDIRECT_URI = "http://localhost:5000/callback"
DISCORD_API = "https://discord.com/api/v10"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
SESSION_LIFETIME = 12 * 60 * 60
STATE_LIFETIME = 10 * 60
GUILD_CACHE_LIFETIME = 30
_SNOWFLAKE = re.compile(r"[1-9][0-9]{0,19}\Z")


class OAuthAuthenticationError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_id(value):
    return (
        isinstance(value, str)
        and bool(_SNOWFLAKE.fullmatch(value))
        and int(value) < 2**64
    )


class DiscordOAuthClient:
    def __init__(self, client_id, client_secret, *, transport=None, timeout=10):
        self.client_id = client_id
        self.client_secret = client_secret
        self.transport = transport or build_opener(NoRedirect()).open
        self.timeout = timeout

    def _request(self, path, *, access_token=None, form=None, query=None):
        url = f"{DISCORD_API}{path}"
        if query:
            url += "?" + urlencode(query)
        headers = {"Accept": "application/json", "User-Agent": "SSupportDashboard/1.0"}
        data = None
        if access_token is not None:
            headers["Authorization"] = f"Bearer {access_token}"
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = urlencode(form).encode("utf-8")
        outgoing = Request(
            url,
            data=data,
            headers=headers,
            method="POST" if form is not None else "GET",
        )
        try:
            with self.transport(outgoing, timeout=self.timeout) as response:
                status = response.status
                if not 200 <= status < 300:
                    raise BadGateway(
                        "Discord could not complete authentication. Try again shortly."
                    )
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise BadGateway(
                        "Discord returned an invalid authentication response."
                    )
                return json.loads(raw) if raw else {}
        except HTTPError as error:
            status = error.code
            error.close()
            if status in (400, 401, 403):
                raise OAuthAuthenticationError(
                    "Discord authorization is no longer valid."
                ) from None
            raise BadGateway(
                "Discord could not complete authentication. Try again shortly."
            ) from None
        except (URLError, OSError, TimeoutError):
            raise BadGateway(
                "Discord is unavailable. Try signing in again shortly."
            ) from None
        except (ValueError, UnicodeError):
            raise BadGateway(
                "Discord returned an invalid authentication response."
            ) from None

    def exchange_code(self, code, redirect_uri, verifier):
        return self._request(
            "/oauth2/token",
            form={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )

    def refresh_token(self, refresh_token):
        return self._request(
            "/oauth2/token",
            form={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )

    def revoke(self, refresh_token):
        return self._request(
            "/oauth2/token/revoke",
            form={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "token": refresh_token,
                "token_type_hint": "refresh_token",
            },
        )

    def user(self, access_token):
        result = self._request("/users/@me", access_token=access_token)
        if not isinstance(result, dict) or not valid_id(result.get("id")):
            raise BadGateway("Discord returned an invalid user profile.")
        return result

    def guilds(self, access_token):
        result = []
        after = None
        while True:
            query = {"limit": 200}
            if after is not None:
                query["after"] = after
            page = self._request(
                "/users/@me/guilds", access_token=access_token, query=query
            )
            if not isinstance(page, list) or any(
                not isinstance(guild, dict) or not valid_id(guild.get("id"))
                for guild in page
            ):
                raise BadGateway("Discord returned an invalid server list.")
            result.extend(page)
            if len(page) < 200:
                return result
            cursor = str(max(int(guild["id"]) for guild in page))
            if after is not None and int(cursor) <= int(after):
                raise BadGateway(
                    "Discord could not finish checking your servers. Try again."
                )
            after = cursor


@dataclass
class OAuthSession:
    user: dict
    access_token: str
    refresh_token: str
    access_expires_at: float
    expires_at: float
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    admin_guild_ids: set = field(default_factory=set)
    guilds: list = field(default_factory=list)
    guilds_checked_at: float | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)


class DiscordOAuthManager:
    def __init__(self, app, *, client=None, clock=None):
        self.app = app
        self.clock = clock or time.time
        self.client_id = (
            app.config.get("DISCORD_CLIENT_ID")
            or os.getenv("DISCORD_CLIENT_ID")
            or DEFAULT_CLIENT_ID
        )
        self.client_secret = (
            app.config.get("DISCORD_CLIENT_SECRET")
            or os.getenv("DISCORD_CLIENT_SECRET")
            or ""
        )
        self.redirect_uri = (
            app.config.get("DISCORD_REDIRECT_URI")
            or os.getenv("DISCORD_REDIRECT_URI")
            or DEFAULT_REDIRECT_URI
        )
        self.client = client or DiscordOAuthClient(self.client_id, self.client_secret)
        self._sessions = {}
        self._pending = {}
        self._lock = threading.RLock()

    def configuration(self):
        if (
            not valid_id(self.client_id)
            or not isinstance(self.client_secret, str)
            or not self.client_secret.strip()
        ):
            raise ServiceUnavailable(
                "Discord sign-in is not configured. Set DISCORD_CLIENT_SECRET and register the dashboard callback URL."
            )
        return self._redirect_configuration()

    def _redirect_configuration(self):
        if not isinstance(self.redirect_uri, str):
            raise ServiceUnavailable(
                "Set DISCORD_REDIRECT_URI to the dashboard callback URL."
            )
        try:
            parsed = urlsplit(self.redirect_uri)
            parsed.port
        except ValueError:
            raise ServiceUnavailable(
                "Set DISCORD_REDIRECT_URI to a valid dashboard callback URL."
            ) from None
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or not re.fullmatch(r"/[A-Za-z0-9_./-]+", parsed.path)
            or ".." in parsed.path
            or "//" in parsed.path
            or parsed.path
            in (
                "/login",
                "/dashboard",
                "/servers",
                "/terms",
                "/privacy",
                "/static",
                "/api",
                "/ssupport.png",
            )
            or parsed.path.startswith(("/api/", "/static/"))
            or (
                parsed.scheme == "http"
                and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ServiceUnavailable(
                "Set DISCORD_REDIRECT_URI to an HTTPS callback URL, or use http://localhost:5000/callback locally."
            )
        return parsed

    def canonical_login_url(self):
        configured = self.configuration()

        def origin(parsed):
            return (
                parsed.scheme.casefold(),
                parsed.hostname.casefold(),
                parsed.port or (443 if parsed.scheme == "https" else 80),
            )

        try:
            same_origin = origin(configured) == origin(urlsplit(request.host_url))
        except (ValueError, AttributeError):
            same_origin = False
        if not same_origin:
            return f"{configured.scheme}://{configured.netloc}/login"
        return None

    def _cleanup(self):
        now = self.clock()
        with self._lock:
            for sid, record in list(self._sessions.items()):
                if record.expires_at <= now:
                    self._sessions.pop(sid, None)
            for state, pending in list(self._pending.items()):
                if pending["expires_at"] <= now:
                    self._pending.pop(state, None)

    def begin_login(self):
        self.configuration()
        self._cleanup()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        with self._lock:
            old = session.get("oauth_state")
            if old:
                self._pending.pop(old, None)
            while len(self._pending) >= 1000:
                self._pending.pop(next(iter(self._pending)))
            self._pending[state] = {
                "verifier": verifier,
                "expires_at": self.clock() + STATE_LIFETIME,
            }
        session["oauth_state"] = state
        return (
            AUTHORIZE_URL
            + "?"
            + urlencode(
                {
                    "client_id": self.client_id,
                    "redirect_uri": self.redirect_uri,
                    "response_type": "code",
                    "scope": "identify guilds",
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "prompt": "consent",
                }
            )
        )

    def _tokens(self, response, previous_refresh=None):
        if not isinstance(response, dict):
            raise BadGateway("Discord returned an invalid token response.")
        access = response.get("access_token")
        refresh = response.get("refresh_token", previous_refresh)
        expires = response.get("expires_in")
        scope = response.get("scope")
        if (
            not isinstance(access, str)
            or not access
            or len(access) > 8192
            or not isinstance(refresh, str)
            or not refresh
            or len(refresh) > 8192
            or type(expires) not in (int, float)
            or not 0 < expires <= 365 * 86400
            or str(response.get("token_type", "Bearer")).casefold() != "bearer"
            or (
                scope is not None
                and (
                    not isinstance(scope, str)
                    or not {"identify", "guilds"}.issubset(scope.split())
                )
            )
        ):
            raise BadGateway("Discord returned an invalid token response.")
        return access, refresh, self.clock() + expires

    def finish_login(self, state, code, denied=False):
        self.configuration()
        expected = session.pop("oauth_state", None)
        with self._lock:
            pending = (
                self._pending.pop(expected, None) if isinstance(expected, str) else None
            )
        if (
            not isinstance(state, str)
            or not isinstance(expected, str)
            or not secrets.compare_digest(state.encode(), expected.encode())
            or pending is None
            or pending["expires_at"] <= self.clock()
        ):
            raise Unauthorized("The Discord sign-in attempt expired. Please try again.")
        if denied:
            raise Unauthorized("Discord sign-in was canceled.")
        if not isinstance(code, str) or not code or len(code) > 4096:
            raise Unauthorized("Discord did not return a valid authorization code.")
        tokens = self._tokens(
            self.client.exchange_code(code, self.redirect_uri, pending["verifier"])
        )
        profile = self.client.user(tokens[0])
        user = self._sanitize_user(profile)
        self._cleanup()
        sid = secrets.token_urlsafe(48)
        record = OAuthSession(user, *tokens, expires_at=self.clock() + SESSION_LIFETIME)
        with self._lock:
            old_sid = session.get("oauth_session")
            if old_sid:
                self._sessions.pop(old_sid, None)
            while len(self._sessions) >= 10000:
                self._sessions.pop(next(iter(self._sessions)))
            self._sessions[sid] = record
        session.clear()
        session.permanent = True
        session["oauth_session"] = sid
        return dict(user)

    def _sanitize_user(self, profile):
        if (
            not isinstance(profile, dict)
            or not valid_id(profile.get("id"))
            or not isinstance(profile.get("username"), str)
        ):
            raise BadGateway("Discord returned an invalid user profile.")
        user_id = profile["id"]
        avatar = profile.get("avatar")
        if isinstance(avatar, str) and re.fullmatch(r"(?:a_)?[a-fA-F0-9]{32}", avatar):
            avatar_url = (
                f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png?size=128"
            )
        else:
            discriminator = profile.get("discriminator")
            index = (
                int(discriminator) % 5
                if isinstance(discriminator, str)
                and discriminator.isdigit()
                and discriminator != "0"
                else (int(user_id) >> 22) % 6
            )
            avatar_url = f"https://cdn.discordapp.com/embed/avatars/{index}.png"
        display_name = profile.get("global_name")
        if not isinstance(display_name, str) or not display_name:
            display_name = profile["username"]
        return {
            "id": user_id,
            "username": profile["username"][:100],
            "display_name": display_name[:100],
            "avatar_url": avatar_url,
        }

    def _record(self, required=False):
        sid = session.get("oauth_session")
        with self._lock:
            record = self._sessions.get(sid) if isinstance(sid, str) else None
            if record is not None and record.expires_at <= self.clock():
                self._sessions.pop(sid, None)
                record = None
        if record is None:
            session.pop("oauth_session", None)
            if required:
                raise Unauthorized("Sign in with Discord to manage your servers.")
        return record

    def current_user(self):
        record = self._record()
        return dict(record.user) if record is not None else None

    def csrf_token(self):
        record = self._record()
        return record.csrf if record is not None else None

    def _invalidate(self):
        sid = session.pop("oauth_session", None)
        with self._lock:
            self._sessions.pop(sid, None)

    def _refresh(self, record):
        try:
            tokens = self._tokens(
                self.client.refresh_token(record.refresh_token), record.refresh_token
            )
        except OAuthAuthenticationError:
            self._invalidate()
            raise Unauthorized(
                "Your Discord authorization expired. Sign in again."
            ) from None
        record.access_token, record.refresh_token, record.access_expires_at = tokens
        record.guilds_checked_at = None

    def guilds(self, force=False):
        record = self._record(required=True)
        with record.lock:
            if self._record(required=True) is not record:
                raise Unauthorized("Sign in again to manage your servers.")
            now = self.clock()
            if record.access_expires_at <= now + 30:
                self._refresh(record)
            if (
                not force
                and record.guilds_checked_at is not None
                and now - record.guilds_checked_at < GUILD_CACHE_LIFETIME
            ):
                return [dict(guild) for guild in record.guilds]
            try:
                guilds = self.client.guilds(record.access_token)
            except OAuthAuthenticationError:
                self._refresh(record)
                try:
                    guilds = self.client.guilds(record.access_token)
                except OAuthAuthenticationError:
                    self._invalidate()
                    raise Unauthorized(
                        "Your Discord authorization was revoked. Sign in again."
                    ) from None
            ids = set()
            memberships = []
            if not isinstance(guilds, list):
                raise BadGateway("Discord could not verify your server permissions.")
            for guild in guilds:
                if not isinstance(guild, dict) or not valid_id(guild.get("id")):
                    raise BadGateway(
                        "Discord could not verify your server permissions."
                    )
                permissions = guild.get("permissions", "0")
                if (
                    not isinstance(permissions, str)
                    or not permissions.isascii()
                    or not permissions.isdigit()
                    or len(permissions) > 30
                ):
                    raise BadGateway(
                        "Discord could not verify your server permissions."
                    )
                can_manage = guild.get("owner") is True or bool(int(permissions) & 8)
                if can_manage:
                    ids.add(guild["id"])
                icon = guild.get("icon")
                icon_url = (
                    f"https://cdn.discordapp.com/icons/{guild['id']}/{icon}.png?size=128"
                    if isinstance(icon, str)
                    and re.fullmatch(r"(?:a_)?[a-fA-F0-9]{32}", icon)
                    else None
                )
                name = guild.get("name")
                memberships.append(
                    {
                        "id": guild["id"],
                        "name": name[:100]
                        if isinstance(name, str) and name
                        else "Discord server",
                        "icon_url": icon_url,
                        "can_manage": can_manage,
                    }
                )
            record.admin_guild_ids = ids
            record.guilds = memberships
            record.guilds_checked_at = self.clock()
            return [dict(guild) for guild in memberships]

    def admin_guild_ids(self, force=False):
        self.guilds(force=force)
        return set(self._record(required=True).admin_guild_ids)

    def logout(self):
        sid = session.get("oauth_session")
        state = session.get("oauth_state")
        with self._lock:
            record = self._sessions.pop(sid, None) if isinstance(sid, str) else None
            if isinstance(state, str):
                self._pending.pop(state, None)
        session.clear()
        if record is not None:
            try:
                with record.lock:
                    self.client.revoke(record.refresh_token)
            except (OAuthAuthenticationError, BadGateway):
                pass


def register_auth_routes(app, *, client=None):
    manager = DiscordOAuthManager(app, client=client)
    app.extensions["discord_oauth"] = manager

    @app.get("/login")
    def discord_login():
        canonical = manager.canonical_login_url()
        if canonical is not None:
            return redirect(canonical)
        return redirect(manager.begin_login())

    @app.get("/callback")
    def discord_callback():
        try:
            manager.finish_login(
                request.args.get("state"),
                request.args.get("code"),
                denied="error" in request.args,
            )
        except (OAuthAuthenticationError, Unauthorized):
            return redirect(
                "/?auth_error=denied"
                if request.args.get("error") == "access_denied"
                else "/?auth_error=expired"
            )
        except ServiceUnavailable:
            return redirect("/?auth_error=configuration")
        except BadGateway:
            return redirect("/?auth_error=unavailable")
        return redirect("/servers")

    try:
        callback_path = manager._redirect_configuration().path
    except ServiceUnavailable:
        callback_path = "/callback"
    if callback_path != "/callback":
        app.add_url_rule(
            callback_path,
            endpoint="discord_callback_custom",
            view_func=discord_callback,
            methods=["GET"],
        )

    return manager
