import os
import discord
import logging
from discord.ext import commands
from discord import app_commands
import json

class JoinLeave(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.logger = logging.getLogger(__name__)

    def check_permissions(self, interaction: discord.Interaction) -> bool:
        return interaction.user.guild_permissions.administrator
    
    def get_welcome_channel(self, guild_id: str):
        config_file = f"configs/{guild_id}.json"
        if os.path.exists(config_file):
            with open(config_file, "r") as f:
                config = json.load(f)
            return config.get("welcome_channel")
        return None
    
    
    
    @app_commands.command(name="welcome channel", description="Set or remove the welcome channel forthe server.")
    @app_commands.describe(action= "The action to perform (set or remove).", channel="The channel to set as the welcome channel.")
    async def welcome_channel(self, interaction: discord.Interaction, action: str, channel: discord.TextChannel = None):
        if not self.check_permissions(interaction):
            await interaction.response.send_message("You do not have permission to use this command.", ephemeral=True)
            return

        guild_id = str(interaction.guild.id)
        config_file = f"configs/{guild_id}.json"

        if action.lower() == "set":
            if channel is None:
                await interaction.response.send_message("Please specify a channel to set as the welcome channel.", ephemeral=True)
                return

            if os.path.exists(config_file):
                with open(config_file, "r") as f:
                    config = json.load(f)
            else:
                config = {}

            config["welcome_channel"] = channel.id

            with open(config_file, "w") as f:
                json.dump(config, f, indent=4)

            await interaction.response.send_message(f"Welcome channel has been set to {channel.mention}.", ephemeral=True)

        elif action.lower() == "remove":
            if os.path.exists(config_file):
                with open(config_file, "r") as f:
                    config = json.load(f)

                if "welcome_channel" in config:
                    del config["welcome_channel"]

                    # Save the updated configuration
                    with open(config_file, "w") as f:
                        json.dump(config, f, indent=4)

                    await interaction.response.send_message("Welcome channel has been removed.", ephemeral=True)
                else:
                    await interaction.response.send_message("No welcome channel is currently set.", ephemeral=True)
            else:
                await interaction.response.send_message("No configuration found for this server.", ephemeral=True)
        else:
            await interaction.response.send_message("Invalid action. Please use 'set' or 'remove'.", ephemeral=True)
            
            
# drafted