import os
import discord
from discord import app_commands
from discord.ext import commands
from datetime import timedelta

class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        
@app_commands.command(name="balance", description="Check your balance.")
async def balance(self, interaction: discord.Interaction):
    balance = 1000
    await interaction.response.send_message(f"Your balance is: {balance} coins.")
    
# drafted