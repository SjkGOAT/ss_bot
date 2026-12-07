import logging
import os

import discord
from discord import app_commands
from discord.ext import commands


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.emojis = {
            "EMPTY_MAILBOX": "📭",
            "HELP_BOOK": "📖",
            "SHIELD": "🛡️",
            "TOOLBOX": "🧰",
            "HOME": "🏠",
            "CLIPBOARD": "📋",
            "CATEGORIES": "🗂️",
            "FOLDER": "📁",
            "COMMAND": "🔹",
            "TIP": "💡",
            "LOCK": "🔒",
        }
        self.emoji_ids = {}
        for name in self.emojis:
            value = os.getenv(f"EMOJI_{name}_ID", "").strip()
            if not value:
                continue
            if (
                len(value) > 20
                or not value.isascii()
                or not value.isdecimal()
                or not 0 < int(value) < 2**64
            ):
                logging.getLogger(__name__).warning(
                    "EMOJI_%s_ID must be a Discord emoji ID; using the default.", name
                )
                continue
            self.emoji_ids[name] = int(value)
            self.emojis[name] = str(
                discord.PartialEmoji(name=name.lower(), id=int(value))
            )

    async def cog_load(self):
        if not self.emoji_ids:
            return
        try:
            application_emojis = {
                item.id: item for item in await self.bot.fetch_application_emojis()
            }
        except (discord.HTTPException, discord.MissingApplicationID):
            application_emojis = {}
            logging.getLogger(__name__).warning(
                "Could not load application emoji details; configured IDs will still be used."
            )
        for name, emoji_id in self.emoji_ids.items():
            resolved = application_emojis.get(emoji_id) or self.bot.get_emoji(emoji_id)
            if resolved is not None:
                self.emojis[name] = str(resolved)

    @commands.hybrid_command(
        name="help", description="Display a list of available commands."
    )
    async def help(self, ctx: commands.Context):
        owners = {
            id(command): cog
            for cog in self.bot.cogs.values()
            for command in cog.walk_app_commands()
        }
        command_type = discord.AppCommandType.chat_input
        roots = {
            command.name: command
            for command in self.bot.tree.get_commands(type=command_type)
        }
        if ctx.guild:
            roots.update(
                (command.name, command)
                for command in self.bot.tree.get_commands(
                    guild=ctx.guild, type=command_type
                )
            )
        cogs = {}
        for root in roots.values():
            for command in (
                root.walk_commands()
                if isinstance(root, app_commands.Group)
                else (root,)
            ):
                if isinstance(command, app_commands.Command):
                    cog = owners.get(id(command)) or command.binding
                    name = (
                        cog.qualified_name if isinstance(cog, commands.Cog) else "Other"
                    )
                    cogs.setdefault(name, []).append(command)

        if not cogs:
            await ctx.send(
                f"{self.emojis['EMPTY_MAILBOX']} No commands available.",
                ephemeral=True,
            )
            return

        icons = {
            "help": self.emojis["HELP_BOOK"],
            "moderation": self.emojis["SHIELD"],
            "utility": self.emojis["TOOLBOX"],
        }
        total = sum(len(category) for category in cogs.values())
        home = discord.Embed(
            title=f"{self.emojis['HOME']} Help Center",
            description=(
                f"{self.emojis['CLIPBOARD']} **{total} commands** · "
                f"{self.emojis['CATEGORIES']} **{len(cogs)} categories**\n\n"
                "Choose a category below to explore commands and their usage."
            ),
            color=discord.Color.blurple(),
        )
        sections = [
            (
                "Home",
                home,
                self.emojis["HOME"],
                "All categories, command counts, and usage tips.",
            )
        ]
        for index, (name, category) in enumerate(sorted(cogs.items())):
            category.sort(key=lambda command: command.qualified_name)
            cog = self.bot.get_cog(name)
            category_emoji = icons.get(name.casefold(), self.emojis["FOLDER"])
            count = f"{len(category)} command{'s' if len(category) != 1 else ''}"
            description = (cog.description if cog else "") or f"{count} available."
            if index < 6:
                preview = ", ".join(
                    f"`/{command.qualified_name}`" for command in category[:3]
                )
                home.add_field(
                    name=f"{category_emoji} {name}"[:256],
                    value=f"**{count}**\n{preview}",
                    inline=True,
                )
            embed = discord.Embed(
                title=f"{category_emoji} {name} Commands"[:256],
                description=(
                    f"{description[:256]}\n\n{self.emojis['CLIPBOARD']} {count}"
                    "\n`<required>` · `[optional]`"
                ),
                color=discord.Color.blurple(),
            )
            for command in category:
                usage = " ".join(
                    f"<{param.display_name}>"
                    if param.required
                    else f"[{param.display_name}]"
                    for param in command.parameters
                )
                details = [
                    f"• `{param.display_name}`: {param.description}"
                    for param in command.parameters
                    if param.description not in ("", "…")
                ]
                value = "\n".join(
                    [
                        command.description or "No description provided.",
                        f"**Usage:** `/{command.qualified_name}{' ' + usage if usage else ''}`",
                        *details,
                    ]
                )
                embed.add_field(
                    name=f"{self.emojis['COMMAND']} /{command.qualified_name}",
                    value=value[:1024],
                    inline=False,
                )
            sections.append((name, embed, category_emoji, count))

        if len(cogs) > 6:
            home.add_field(
                name=f"{self.emojis['CATEGORIES']} More categories",
                value=f"Explore {len(cogs) - 6} more categories using the dropdown.",
                inline=False,
            )
        home.add_field(
            name=f"{self.emojis['TIP']} Quick guide",
            value="Run commands using `/command`.\n`<argument>` is required · `[argument]` is optional.\nUse the dropdown to browse categories.",
            inline=False,
        )
        if self.bot.user:
            for _, embed, _, _ in sections:
                embed.set_author(
                    name=self.bot.user.display_name,
                    icon_url=self.bot.user.display_avatar.url,
                )

        emojis = self.emojis

        class HelpView(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=180)
                self.index = 0
                self.update()

            async def interaction_check(self, interaction):
                if interaction.user.id == ctx.author.id:
                    return True
                await interaction.response.send_message(
                    f"{emojis['LOCK']} Run `/help` to open your own menu.",
                    ephemeral=True,
                )
                return False

            async def on_timeout(self):
                for item in self.children:
                    item.disabled = True
                try:
                    await self.message.edit(view=self)
                except discord.HTTPException:
                    pass

            def update(self):
                self.category.options = [
                    discord.SelectOption(
                        label=label[:100],
                        value=str(index),
                        emoji=emoji,
                        description=summary[:100],
                        default=index == self.index,
                    )
                    for index, (label, _, emoji, summary) in enumerate(sections)
                ]
                self.home.disabled = self.index == 0
                sections[self.index][1].set_footer(
                    text=f"Requested by {ctx.author} · Expires after 3m of inactivity"
                )

            async def show(self, interaction):
                self.update()
                await interaction.response.edit_message(
                    embed=sections[self.index][1], view=self
                )

            @discord.ui.select(placeholder="Choose a command category...")
            async def category(self, interaction, select):
                self.index = int(select.values[0])
                await self.show(interaction)

            @discord.ui.button(
                label="Home",
                emoji=emojis["HOME"],
                style=discord.ButtonStyle.primary,
                row=1,
            )
            async def home(self, interaction, button):
                self.index = 0
                await self.show(interaction)

        view = HelpView()
        view.message = await ctx.send(embed=home, view=view, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Help(bot))
