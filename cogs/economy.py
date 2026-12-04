import asyncio
import logging
import os
import secrets
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

# loads JSON object functions from json_store.py
from cogs.json_store import JsonDocumentStore


logger = logging.getLogger(__name__)

# default variables
STARTING_BALANCE = 1000
DAILY_COOLDOWN = 24 * 60 * 60
WORK_COOLDOWN = 60 * 60
MAX_AMOUNT = 1_000_000

# object defining the economy database and its methods for managing user accounts, transactions, and balances
class EconomyDatabase:
    def __init__(self, path):
        self.path = str(path)
        self.store = JsonDocumentStore(path, {
            "version": 1,
            "economy_accounts": {},
            "economy_transactions": {},
            "economy_next_transaction_id": 1,
        })
        self.closed = False

    @property
    def closed(self):
        return self.store.closed

    @closed.setter
    def closed(self, value):
        self.store.closed = bool(value)

    @staticmethod
    def _account(document, guild_id, user_id, now):
        guild = document["economy_accounts"].setdefault(str(guild_id), {})
        key = str(user_id)
        account = guild.get(key)
        if account is None:
            account = {
                "wallet": STARTING_BALANCE,
                "bank": 0,
                "daily_at": None,
                "work_at": None,
                "daily_streak": 0,
                "created_at": now,
                "updated_at": now,
            }
            guild[key] = account
        return account

    @staticmethod
    def _receipt(document, interaction_id, guild_id):
        receipt = document["economy_transactions"].get(str(interaction_id))
        if receipt and receipt["guild_id"] == guild_id:
            return receipt
        return None

    @staticmethod
    def _record(document, interaction_id, guild_id, actor_id, target_id, kind, amount, now):
        key = str(interaction_id)
        if key in document["economy_transactions"]:
            raise ValueError("The interaction has already been recorded.")
        transaction_id = document["economy_next_transaction_id"]
        document["economy_next_transaction_id"] = transaction_id + 1
        document["economy_transactions"][key] = {
            "id": transaction_id,
            "guild_id": guild_id,
            "actor_id": actor_id,
            "target_id": target_id,
            "kind": kind,
            "amount": amount,
            "created_at": now,
        }

    @staticmethod
    def _result(account, **fields):
        result = {"wallet": account["wallet"], "bank": account["bank"]}
        result.update(fields)
        return result

    def get_account(self, guild_id, user_id, now=None):
        now = time.time() if now is None else now
        with self.store.document(write=True) as document:
            account = self._account(document, guild_id, user_id, now)
            return self._result(account, daily_streak=account["daily_streak"])

    def close(self):
        self.closed = True
        self.store.close()

    def claim_daily(self, guild_id, user_id, interaction_id, now=None):
        now = time.time() if now is None else now
        with self.store.document(write=True) as document:
            account = self._account(document, guild_id, user_id, now)
            receipt = self._receipt(document, interaction_id, guild_id)
            if receipt:
                return self._result(account, status="duplicate", amount=receipt["amount"], kind=receipt["kind"])
            previous = account["daily_at"]
            if previous is not None and now < previous + DAILY_COOLDOWN:
                return self._result(account, status="cooldown", available_at=previous + DAILY_COOLDOWN)
            streak = min(account["daily_streak"] + 1, 7) if previous is not None and now - previous <= 48 * 60 * 60 else 1
            reward = 100 + (streak - 1) * 25
            account["wallet"] += reward
            account["daily_at"] = now
            account["daily_streak"] = streak
            account["updated_at"] = now
            self._record(document, interaction_id, guild_id, user_id, user_id, "daily", reward, now)
            return self._result(account, status="claimed", amount=reward, streak=streak)

    def claim_work(self, guild_id, user_id, interaction_id, reward, now=None):
        if reward <= 0 or reward > MAX_AMOUNT:
            return {"status": "invalid"}
        now = time.time() if now is None else now
        with self.store.document(write=True) as document:
            account = self._account(document, guild_id, user_id, now)
            receipt = self._receipt(document, interaction_id, guild_id)
            if receipt:
                return self._result(account, status="duplicate", amount=receipt["amount"], kind=receipt["kind"])
            previous = account["work_at"]
            if previous is not None and now < previous + WORK_COOLDOWN:
                return self._result(account, status="cooldown", available_at=previous + WORK_COOLDOWN)
            account["wallet"] += reward
            account["work_at"] = now
            account["updated_at"] = now
            self._record(document, interaction_id, guild_id, user_id, user_id, "work", reward, now)
            return self._result(account, status="claimed", amount=reward)

    def transfer(self, guild_id, sender_id, recipient_id, amount, interaction_id, now=None):
        now = time.time() if now is None else now
        if amount <= 0 or amount > MAX_AMOUNT or sender_id == recipient_id:
            return {"status": "invalid"}
        with self.store.document(write=True) as document:
            sender = self._account(document, guild_id, sender_id, now)
            receipt = self._receipt(document, interaction_id, guild_id)
            if receipt:
                return self._result(sender, status="duplicate", amount=receipt["amount"])
            if sender["wallet"] < amount:
                return self._result(sender, status="insufficient")
            recipient = self._account(document, guild_id, recipient_id, now)
            sender["wallet"] -= amount
            sender["updated_at"] = now
            recipient["wallet"] += amount
            recipient["updated_at"] = now
            self._record(document, interaction_id, guild_id, sender_id, recipient_id, "transfer", amount, now)
            return self._result(sender, status="transferred", amount=amount)

    def move_funds(self, guild_id, user_id, amount, interaction_id, direction, now=None):
        now = time.time() if now is None else now
        if amount <= 0 or amount > MAX_AMOUNT or direction not in ("deposit", "withdraw"):
            return {"status": "invalid"}
        with self.store.document(write=True) as document:
            account = self._account(document, guild_id, user_id, now)
            receipt = self._receipt(document, interaction_id, guild_id)
            if receipt:
                return self._result(account, status="duplicate", amount=receipt["amount"])
            source = "wallet" if direction == "deposit" else "bank"
            destination = "bank" if direction == "deposit" else "wallet"
            if account[source] < amount:
                return self._result(account, status="insufficient")
            account[source] -= amount
            account[destination] += amount
            account["updated_at"] = now
            self._record(document, interaction_id, guild_id, user_id, user_id, direction, amount, now)
            return self._result(account, status="moved", amount=amount)

    def leaderboard(self, guild_id, limit=10):
        with self.store.document() as document:
            guild = document["economy_accounts"].get(str(guild_id), {})
            rows = [
                {
                    "user_id": int(user_id),
                    "wallet": account["wallet"],
                    "bank": account["bank"],
                    "total": account["wallet"] + account["bank"],
                }
                for user_id, account in guild.items()
            ]
            rows.sort(key=lambda row: (-row["total"], row["user_id"]))
            return rows if limit < 0 else rows[:limit]

    def history(self, guild_id, user_id, limit=10):
        with self.store.document() as document:
            transactions = [
                transaction
                for transaction in document["economy_transactions"].values()
                if transaction["guild_id"] == guild_id
                and (transaction["actor_id"] == user_id or transaction["target_id"] == user_id)
            ]
            transactions.sort(key=lambda transaction: transaction["id"], reverse=True)
            if limit >= 0:
                transactions = transactions[:limit]
            fields = ("kind", "amount", "actor_id", "target_id", "created_at")
            return [{key: transaction[key] for key in fields} for transaction in transactions]

# commands and cog defining
class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        path = os.getenv("ECONOMY_JSON_DATABASE") or Path(__file__).resolve().parent.parent / "data" / "bot.json"
        self.database = EconomyDatabase(path)

    async def cog_unload(self):
        self.database.close()

    async def _run(self, method, *args):
        return await asyncio.to_thread(method, *args)

    def _currency(self, amount):
        return f"{amount:,} coin{'s' if amount != 1 else ''}"

    def _relative_time(self, timestamp):
        return f"<t:{int(timestamp)}:R>"

    # /balance
    @app_commands.command(name="balance", description="Check your wallet and bank balance.")
    @app_commands.guild_only()
    async def balance(self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        account = await self._run(self.database.get_account, interaction.guild_id, member.id)
        embed = discord.Embed(title=f"{member.display_name}'s balance", color=discord.Color.gold())
        embed.add_field(name="Wallet", value=self._currency(account["wallet"]), inline=True)
        embed.add_field(name="Bank", value=self._currency(account["bank"]), inline=True)
        embed.add_field(name="Total", value=self._currency(account["wallet"] + account["bank"]), inline=True)
        embed.add_field(name="Daily streak", value=f"{account['daily_streak']} day{'s' if account['daily_streak'] != 1 else ''}", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=False)

    # /daily
    @app_commands.command(name="daily", description="Claim your daily reward; consecutive claims increase it.")
    @app_commands.guild_only()
    async def daily(self, interaction: discord.Interaction):
        result = await self._run(
            self.database.claim_daily, interaction.guild_id, interaction.user.id, interaction.id
        )
        if result["status"] == "cooldown":
            await interaction.response.send_message(
                f"You already claimed today's reward. Try again {self._relative_time(result['available_at'])}.",
                ephemeral=False,)
            return
        if result["status"] == "duplicate":
            await interaction.response.send_message("This reward claim was already processed.", ephemeral=False)
            return
        await interaction.response.send_message(
            f"You claimed {self._currency(result['amount'])}. Daily streak: **{result['streak']}**. "
            f"Wallet: **{self._currency(result['wallet'])}**.",
            ephemeral=False,
        )

    # /work
    @app_commands.command(name="work", description="Work for coins once per hour.")
    @app_commands.guild_only()
    async def work(self, interaction: discord.Interaction):
        reward = secrets.randbelow(81) + 40
        result = await self._run(
            self.database.claim_work, interaction.guild_id, interaction.user.id,
            interaction.id, reward,
        )
        if result["status"] == "cooldown":
            await interaction.response.send_message(
                f"You're taking a break. You can work again {self._relative_time(result['available_at'])}.",
                ephemeral=False,
            )
            return
        if result["status"] == "duplicate":
            await interaction.response.send_message("This work shift was already processed.", ephemeral=False)
            return
        await interaction.response.send_message(
            f"You earned {self._currency(result['amount'])}. Wallet: **{self._currency(result['wallet'])}**.",
            ephemeral=False,
        )

    # /transfer
    @app_commands.command(name="transfer", description="Send coins from your wallet to another server member.")
    @app_commands.guild_only()
    @app_commands.describe(member="The member to pay.", amount="Coins to send from your wallet.")
    async def transfer(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, MAX_AMOUNT],
    ):
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Choose another human server member.", ephemeral=False)
            return
        result = await self._run(
            self.database.transfer, interaction.guild_id, interaction.user.id,
            member.id, amount, interaction.id,
        )
        if result["status"] == "insufficient":
            await interaction.response.send_message(
                f"You need {self._currency(amount)} in your wallet. Your wallet has {self._currency(result['wallet'])}.",
                ephemeral=False,
            )
            return
        if result["status"] == "duplicate":
            await interaction.response.send_message("This transfer was already processed.", ephemeral=False)
            return
        await interaction.response.send_message(
            f"Sent {self._currency(amount)} to {member.mention}. Wallet: **{self._currency(result['wallet'])}**.",
            ephemeral=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _bank_command(self, interaction, amount, direction):
        result = await self._run(
            self.database.move_funds, interaction.guild_id, interaction.user.id,
            amount, interaction.id, direction,
        )
        if result["status"] == "insufficient":
            source_name = "wallet" if direction == "deposit" else "bank"
            await interaction.response.send_message(
                f"Your {source_name} only has {self._currency(result[source_name])}.", ephemeral=False
            )
            return
        if result["status"] == "duplicate":
            await interaction.response.send_message("This bank transaction was already processed.", ephemeral=False)
            return
        action = "Deposited" if direction == "deposit" else "Withdrew"
        await interaction.response.send_message(
            f"{action} {self._currency(amount)}. Wallet: **{self._currency(result['wallet'])}** · "
            f"Bank: **{self._currency(result['bank'])}**.", ephemeral=False
        )

    # /deposit
    @app_commands.command(name="deposit", description="Move coins from your wallet into your bank.")
    @app_commands.guild_only()
    async def deposit(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, MAX_AMOUNT]):
        await self._bank_command(interaction, amount, "deposit")

    # /withdraw
    @app_commands.command(name="withdraw", description="Move coins from your bank into your wallet.")
    @app_commands.guild_only()
    async def withdraw(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, MAX_AMOUNT]):
        await self._bank_command(interaction, amount, "withdraw")

    # /leaderboard
    @app_commands.command(name="leaderboard", description="View the richest members in this server.")
    @app_commands.guild_only()
    async def leaderboard(self, interaction: discord.Interaction):
        rows = await self._run(self.database.leaderboard, interaction.guild_id, 10)
        if not rows:
            await interaction.response.send_message("No economy accounts yet. Use /daily to get started.", ephemeral=False)
            return
        lines = []
        for rank, row in enumerate(rows, 1):
            member = interaction.guild.get_member(row["user_id"])
            name = discord.utils.escape_markdown(member.display_name) if member else f"Member {row['user_id']}"
            lines.append(f"**{rank}.** {name} — {self._currency(row['total'])}")
        embed = discord.Embed(title=f"{interaction.guild.name} economy leaderboard", description="\n".join(lines), color=discord.Color.gold())
        embed.set_footer(text="Wallet + bank balance")
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    # /transactions
    @app_commands.command(name="transactions", description="View your recent economy activity.")
    @app_commands.guild_only()
    async def transactions(self, interaction: discord.Interaction):
        rows = await self._run(self.database.history, interaction.guild_id, interaction.user.id, 10)
        if not rows:
            await interaction.response.send_message("You don't have any transactions yet.", ephemeral=False)
            return
        lines = []
        for row in rows:
            timestamp = int(row["created_at"])
            if row["kind"] == "transfer" and row["actor_id"] == interaction.user.id:
                description = f"Sent to <@{row['target_id']}>"
            elif row["kind"] == "transfer":
                description = f"Received from <@{row['actor_id']}>"
            else:
                description = row["kind"].replace("_", " ").title()
            lines.append(f"<t:{timestamp}:R> · {description} · {self._currency(row['amount'])}")
        embed = discord.Embed(title="Recent transactions", description="\n".join(lines), color=discord.Color.gold())
        await interaction.response.send_message(embed=embed, ephemeral=False, allowed_mentions=discord.AllowedMentions.none())

    async def cog_app_command_error(self, interaction, error):
        original = getattr(error, "original", error)
        if isinstance(original, discord.HTTPException):
            message = "The economy command couldn't complete. Please retry."
        else:
            logger.exception("Economy command failed", exc_info=original)
            message = "The economy command failed. Your saved balance and transaction records remain intact."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=False)
        else:
            await interaction.response.send_message(message, ephemeral=False)


async def setup(bot):
    await bot.add_cog(Economy(bot))
