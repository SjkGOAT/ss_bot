import os
import discord
import random
from discord import app_commands
from discord.ext import commands
import json
from cogs.json_store import JsonDocumentStore
from datetime import datetime, timedelta

class Ticket(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.ticket_store = JsonDocumentStore("tickets.json", defaults={})
    
    # utility functions
    def get_ticket_data(self):
        with self.ticket_store.document() as data:
            return data
    
    def save_ticket_data(self, data):
        with self.ticket_store.document(write=True) as store:
            store.clear()
            store.update(data)
    
    def create_ticket_channel(self, guild, user):
        ticket_data = self.get_ticket_data()
        ticket_number = len(ticket_data) + 1
        channel_name = f"ticket-{ticket_number}"
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        channel = guild.create_text_channel(channel_name, overwrites=overwrites)
        ticket_data[str(channel.id)] = {
            "user_id": user.id,
            "created_at": datetime.utcnow().isoformat()
        }
        self.save_ticket_data(ticket_data)
        return channel
    
    def close_ticket_channel(self, channel):
        ticket_data = self.get_ticket_data()
        if str(channel.id) in ticket_data:
            del ticket_data[str(channel.id)]
            self.save_ticket_data(ticket_data)
            return True
        return False
    
    def get_ticket_info(self, channel):
        ticket_data = self.get_ticket_data()
        return ticket_data.get(str(channel.id), None)
    
    def is_ticket_channel(self, channel):
        ticket_data = self.get_ticket_data()
        return str(channel.id) in ticket_data
    
    def get_ticket_user(self, channel):
        ticket_info = self.get_ticket_info(channel)
        if ticket_info:
            return self.bot.get_user(ticket_info["user_id"])
        return None
    
    def get_ticket_age(self, channel):
        ticket_info = self.get_ticket_info(channel)
        if ticket_info:
            created_at = datetime.fromisoformat(ticket_info["created_at"])
            return datetime.utcnow() - created_at
        return None
    
    def get_ticket_number(self, channel):
        ticket_data = self.get_ticket_data()
        for index, (chan_id, info) in enumerate(ticket_data.items(), start=1):
            if str(channel.id) == chan_id:
                return index
        return None
    
    def ticket_exists_for_user(self, user):
        ticket_data = self.get_ticket_data()
        for info in ticket_data.values():
            if info["user_id"] == user.id:
                return True
        return False
    
    def opening_ticket_message(self, user):
        embed = discord.Embed(
            title="Ticket Created",
            description=f"Hello {user.mention}, your ticket has been created. Please describe your issue and a staff member will assist you shortly.",
            color=discord.Color.green()
        ) 
        view = discord.ui.View()
        button = discord.ui.Button(label="Close Ticket", style=discord.ButtonStyle.red)
        async def button_callback(interaction: discord.Interaction):
            channel = interaction.channel
            if self.is_ticket_channel(channel):
                self.close_ticket_channel(channel)
                await channel.delete()

        button.callback = button_callback
        view.add_item(button)
        return embed, view
    
    def ticket_settings_config(self):
        return {
            "ticket_category": None,
            "ticket_access_roles": [],
            "ticket_message": "Please describe your issue and a staff member will assist you shortly.",
            "ticket_embed_color": discord.Color.blue(),
            "ticket_button_label": "Create Ticket",
            "ticket_button_style": discord.ButtonStyle.green,
            "ticket_close_button_label": "Close Ticket",
            "ticket_open_ping_roles": [],
        }
        
    @app_commands.command(name="ticket panel", description="Create a ticket panel.")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticket_panel(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="Ticket Panel",
            description="Click the button below to create a ticket.",
            color=discord.Color.blue()
        )
        view = discord.ui.View()
        button = discord.ui.Button(label="Create Ticket", style=discord.ButtonStyle.green)
        
        async def button_callback(interaction: discord.Interaction):
            if self.ticket_exists_for_user(interaction.user):
                await interaction.response.send_message("You already have an open ticket.", ephemeral=True)
                return
            channel = self.create_ticket_channel(interaction.guild, interaction.user)
            embed, view = self.opening_ticket_message(interaction.user)
            await channel.send(embed=embed, view=view)
            await interaction.response.send_message(f"Ticket created: {channel.mention}", ephemeral=True)
        
        button.callback = button_callback
        view.add_item(button)
        await interaction.response.send_message(embed=embed, view=view)
        
    # close ticket command
    @app_commands.command(name="close ticket", description="Close the current ticket.")
    async def close_ticket(self, interaction: discord.Interaction):
        channel = interaction.channel
        if self.is_ticket_channel(channel):
            self.close_ticket_channel(channel)
            await channel.delete()
        else:
            await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
            
    @app_commands.command(name="ticket info", description="Get information about the current ticket.")
    async def ticket_info(self, interaction: discord.Interaction):
        channel = interaction.channel
        if self.is_ticket_channel(channel):
            ticket_info = self.get_ticket_info(channel)
            user = self.get_ticket_user(channel)
            age = self.get_ticket_age(channel)
            ticket_number = self.get_ticket_number(channel)
            embed = discord.Embed(
                title=f"Ticket Info - Ticket #{ticket_number}",
                description=f"Information about this ticket.",
                color=discord.Color.blue()
            )
            embed.add_field(name="User", value=user.mention if user else "Unknown", inline=True)
            embed.add_field(name="Created At", value=ticket_info["created_at"], inline=True)
            embed.add_field(name="Age", value=str(age), inline=True)
            await interaction.response.send_message(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message("This is not a ticket channel.", ephemeral=True)
            
    @app_commands.command(name="ticket settings", description="Get the settings for the ticket system.")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticket_settings(self, interaction: discord.Interaction):
        settings = self.ticket_settings_config()
        embed = discord.Embed(
            title="Ticket Settings",
            description="Current configuration for the ticket system.",
            color=discord.Color.blue()
        )
        for key, value in settings.items():
            embed.add_field(name=key, value=str(value), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        
# draft