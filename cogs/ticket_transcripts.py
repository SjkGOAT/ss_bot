import asyncio
import copy
import html
import os
import re
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cogs.json_store import JsonDocumentStore

MESSAGE_LIMIT = 5000
MAX_CONTENT_BYTES = 10 * 1024 * 1024
EXPORT_TIMEOUT = 60
ARCHIVE_LIMIT = 500
_ID = re.compile(r"[a-f0-9]{32}\Z")
_GUILD = re.compile(r"[1-9][0-9]{0,19}\Z")
LIMITATIONS = (
    "This is a snapshot of messages visible to the bot at export time. Deleted messages, "
    "thread conversations, reactions, and changes made after retrieval are not included. "
    "Attachments are links only; file contents are not copied and Discord links may expire. "
    "Times are shown in UTC."
)


def timestamp(value):
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc).isoformat()
            if value.tzinfo
            else value.replace(tzinfo=timezone.utc).isoformat()
        )
    return str(value or "Unknown")[:100]


def escaped(value, limit=20000):
    return html.escape(str(value or "")[:limit], quote=True)


def safe_link(url, label):
    value = str(url or "")
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not any(ord(character) < 33 for character in value)
        )
    except ValueError:
        valid = False
    if not valid:
        return escaped(label)
    return f'<a href="{escaped(value, 4096)}" rel="noreferrer noopener" target="_blank">{escaped(label, 1000)}</a>'


def render_message(message):
    author = message.author
    name = getattr(author, "display_name", None) or getattr(
        author, "name", "Unknown author"
    )
    author_id = str(getattr(author, "id", "unknown"))
    sent = timestamp(message.created_at)
    edited = getattr(message, "edited_at", None)
    edited_text = f" · Edited {escaped(timestamp(edited))}" if edited else ""
    parts = [
        f'<article class="message"><header><strong>{escaped(name, 256)}</strong> '
        f"<span>{escaped(author_id)}{' · Bot' if getattr(author, 'bot', False) else ''}</span></header>"
        f'<div class="time">{escaped(sent)}{edited_text} · Message {escaped(message.id)}</div>'
        f'<div class="content">{escaped(getattr(message, "content", ""))}</div>'
    ]
    for embed in list(getattr(message, "embeds", []))[:10]:
        data = embed.to_dict()
        parts.append('<section class="embed">')
        if data.get("author", {}).get("name"):
            parts.append(f"<p>{escaped(data['author']['name'], 256)}</p>")
        if data.get("title"):
            parts.append(f"<h3>{safe_link(data.get('url'), data['title'])}</h3>")
        if data.get("description"):
            parts.append(
                f'<div class="content">{escaped(data["description"], 4096)}</div>'
            )
        for field in data.get("fields", [])[:25]:
            parts.append(
                f'<h4>{escaped(field.get("name"), 256)}</h4><div class="content">{escaped(field.get("value"), 1024)}</div>'
            )
        for key in ("image", "thumbnail", "video"):
            if data.get(key, {}).get("url"):
                parts.append(f"<p>{safe_link(data[key]['url'], f'Embedded {key}')}</p>")
        if data.get("footer", {}).get("text"):
            parts.append(f'<p class="time">{escaped(data["footer"]["text"], 2048)}</p>')
        parts.append("</section>")
    for attachment in list(getattr(message, "attachments", []))[:10]:
        name = getattr(attachment, "filename", "Attachment")
        size = getattr(attachment, "size", 0)
        parts.append(
            f'<p class="attachment">Attachment: {safe_link(getattr(attachment, "url", None), name)} ({escaped(size)} bytes; link only)</p>'
        )
    if getattr(message, "stickers", None):
        parts.append(
            "<p>Stickers: "
            + ", ".join(
                escaped(getattr(item, "name", "Sticker"), 256)
                for item in list(message.stickers)[:3]
            )
            + "</p>"
        )
    reference = getattr(message, "reference", None)
    if reference and getattr(reference, "message_id", None):
        parts.append(
            f'<p class="time">Reply to message {escaped(reference.message_id)}</p>'
        )
    parts.append("</article>")
    return "".join(parts)


async def collect_history(channel):
    rendered = []
    content_bytes = 0
    truncated = False
    notes = []
    newest_id = None
    async for message in channel.history(limit=MESSAGE_LIMIT + 1, oldest_first=False):
        if newest_id is None:
            newest_id = str(message.id)
        if len(rendered) >= MESSAGE_LIMIT:
            truncated = True
            notes.append(
                f"Only the most recent {MESSAGE_LIMIT:,} messages were exported; earlier messages remain in Discord."
            )
            break
        fragment = render_message(message)
        size = len(fragment.encode("utf-8"))
        if content_bytes + size > MAX_CONTENT_BYTES:
            truncated = True
            notes.append(
                "The 10 MiB transcript content limit was reached; earlier messages were not exported."
            )
            break
        rendered.append(fragment)
        content_bytes += size
    rendered.reverse()
    return {
        "html": "\n".join(rendered),
        "message_count": len(rendered),
        "truncated": truncated,
        "notes": notes,
        "newest_message_id": newest_id,
    }


def render_document(metadata, body, notes):
    title = f"Ticket #{metadata['ticket_number']} transcript"
    details = {
        "Server": f"{metadata['guild_name']} ({metadata['guild_id']})",
        "Channel": f"#{metadata['channel_name']} ({metadata['channel_id']})",
        "Ticket owner ID": metadata["owner_id"],
        "Panel": metadata["panel_serial"],
        "Exported by ID": metadata["exported_by"],
        "Exported at": metadata["created_at"],
        "Archive expires at": metadata["expires_at"],
        "Messages included": metadata["message_count"],
        "Export reason": metadata["reason"],
    }
    rows = "".join(
        f"<dt>{escaped(label)}</dt><dd>{escaped(value, 1000)}</dd>"
        for label, value in details.items()
    )
    warnings = "".join(f'<p class="warning">{escaped(note)}</p>' for note in notes)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>{escaped(title)}</title><style>body{{font:15px/1.65 system-ui,sans-serif;color:#18222d;background:#f5f7fa;margin:0}}main{{max-width:900px;margin:auto;padding:40px 24px}}h1{{font-size:28px;margin-bottom:8px}}h3,h4{{margin:6px 0}}dl{{display:grid;grid-template-columns:160px 1fr;gap:4px 16px}}dt,.time,header span{{color:#586575;font-size:12px}}dd{{margin:0;overflow-wrap:anywhere}}.message{{background:white;border:1px solid #dce1e7;padding:18px 22px;margin:14px 0;border-radius:8px;break-inside:avoid}}header span{{margin-left:8px}}.content{{white-space:pre-wrap;overflow-wrap:anywhere}}.embed{{border-left:3px solid #7a8da3;background:#f7f9fb;padding:12px 16px;margin-top:12px}}a{{color:#075d89;overflow-wrap:anywhere}}.warning{{background:#fff3d3;border:1px solid #d7b755;padding:12px}}.notice{{font-size:13px;color:#586575}}@media print{{body{{background:white}}main{{padding:0}}}}</style></head><body><main><h1>{escaped(title)}</h1><p>Private support conversation archive</p><dl>{rows}</dl>{warnings}<p class="notice">{escaped(LIMITATIONS)}</p>{body or "<p>No messages were visible in this channel.</p>"}<footer class="notice">End of transcript. {escaped(LIMITATIONS)}</footer></main></body></html>"""


class TranscriptStore:
    def __init__(self, root=None):
        self.root = (
            Path(
                root
                or os.getenv("TICKET_TRANSCRIPTS_DIR")
                or Path(__file__).resolve().parents[1] / "data" / "transcripts"
            )
            .expanduser()
            .resolve()
        )
        self.index = JsonDocumentStore(self.root / "index.json", {"guilds": {}})

    def _path(self, guild_id, archive_id):
        guild_id = str(guild_id)
        if (
            not _GUILD.fullmatch(guild_id)
            or int(guild_id) >= 2**64
            or not _ID.fullmatch(str(archive_id))
        ):
            raise ValueError("Invalid transcript identifier.")
        directory = self.root / guild_id
        if directory.resolve().parent != self.root:
            raise ValueError("Invalid transcript directory.")
        path = directory / f"{archive_id}.html"
        if path.resolve().parent != directory.resolve() or path.is_symlink():
            raise ValueError("Invalid transcript file.")
        return path

    def save(self, metadata, body, notes):
        self.purge_expired()
        archive_id = secrets.token_hex(16)
        metadata = {**copy.deepcopy(metadata), "id": archive_id, "notes": list(notes)}
        path = self._path(metadata["guild_id"], archive_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        content = render_document(metadata, body, notes)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".transcript-", suffix=".tmp", dir=path.parent
        )
        try:
            with os.fdopen(
                descriptor, "w", encoding="utf-8", newline="\n"
            ) as destination:
                destination.write(content)
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary, path)
            with self.index.document(write=True) as document:
                guild = document["guilds"].setdefault(str(metadata["guild_id"]), {})
                if len(guild) >= ARCHIVE_LIMIT:
                    raise ValueError(
                        "This server has 500 saved transcripts. Delete older archives before exporting more."
                    )
                guild[archive_id] = metadata
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        return metadata

    def list(self, guild_id):
        self.purge_expired()
        with self.index.document() as document:
            values = list(document["guilds"].get(str(guild_id), {}).values())
        return sorted(
            copy.deepcopy(values), key=lambda item: item["created_at"], reverse=True
        )

    def read(self, guild_id, archive_id):
        self.purge_expired()
        with self.index.document() as document:
            metadata = copy.deepcopy(
                document["guilds"].get(str(guild_id), {}).get(archive_id)
            )
        if metadata is None:
            raise FileNotFoundError("This transcript does not exist or has expired.")
        path = self._path(guild_id, archive_id)
        return metadata, path.read_bytes()

    def delete(self, guild_id, archive_id):
        path = self._path(guild_id, archive_id)
        with self.index.document(write=True) as document:
            guild = document["guilds"].get(str(guild_id), {})
            if archive_id not in guild:
                return False
            path.unlink(missing_ok=True)
            guild.pop(archive_id)
        return True

    def purge_expired(self):
        now = datetime.now(timezone.utc).isoformat()
        with self.index.document(write=True) as document:
            for guild_id, records in document["guilds"].items():
                for archive_id, record in list(records.items()):
                    if record["expires_at"] <= now:
                        self._path(guild_id, archive_id).unlink(missing_ok=True)
                        records.pop(archive_id)

    def close(self):
        self.index.close()


async def export_transcript(store, channel, ticket, panel, *, exported_by, reason):
    permissions = channel.permissions_for(channel.guild.me)
    if not permissions.view_channel or not permissions.read_message_history:
        raise ValueError(
            "The bot needs View Channel and Read Message History to save a transcript."
        )
    history = await asyncio.wait_for(collect_history(channel), timeout=EXPORT_TIMEOUT)
    now = datetime.now(timezone.utc)
    metadata = {
        "guild_id": str(channel.guild.id),
        "guild_name": channel.guild.name,
        "channel_id": str(channel.id),
        "channel_name": channel.name,
        "ticket_number": ticket.get("ticket_number", channel.id),
        "panel_serial": str(ticket["panel_serial"]),
        "owner_id": str(ticket["user_id"]),
        "created_at": now.isoformat(),
        "expires_at": (
            now + timedelta(days=panel["transcript_retention_days"])
        ).isoformat(),
        "exported_by": str(exported_by),
        "reason": reason,
        "message_count": history["message_count"],
        "truncated": history["truncated"],
        "newest_message_id": history["newest_message_id"],
    }
    return await asyncio.to_thread(
        store.save, metadata, history["html"], history["notes"]
    )
