# SSupport Bot

![SSupport Bot](https://cdn.discordapp.com/icons/1377616434078945280/07047ba66e0745210fc10de77cee257f.webp?size=1536)

![Hackatime Badge](https://hackatime.hackclub.com/api/v1/badge/U0CNWC36Q4V/SjkGOAT/ss_bot)

-  **SSupport Bot** is a multifunctionality Discord Bot built for developers that need ONE functional bot that does everything.

-  The bot's features include:
    1. Security Setup (inspired by Wick)
    2. Anti-Nuke
    3. Anti-Raid
    4. Ticket Panels
    5. Utility Functions (like /embed and others)
    6. Economy System
    7. Message Counting System
    8. Welcome and Goodbye messages + Join Roles
    9. An easy to use dashboard to set everything up.
    10. Webhook message and embed composer with a live preview.


## Installation Guide

To setup this open-source repo for your OWN Discord Bot, you should do the following:

1.  Copy `.env.example` to `.env` and fill in your settings.

    - **Fill the following from the** [Discord Developer Portal](https://discord.com/developers/applications):

    1. ```DISCORD_TOKEN=put_your_discord_bot_token_here```

    2. ```DISCORD_CLIENT_ID=your_discord_bot_client_id_here```
    3. ```DISCORD_CLIENT_SECRET=your_discord_bot_client_secret_here```
    4. ```DISCORD_REDIRECT_URI=your_discord_bot_redirect_uri_here```

    - **Fill the following:**

    1. ```OWNER_ID=your_discord_user_id_here```
        -> Copy paste your Discord Account's user ID.

    2. ```SS_DASHBOARD_HOST=hostname_or_ip_here```
    -> The server's IP or hostname (where you are hosting the bot)


2. Run the following commands in your terminal. (You need latest Python version installed):

    1. ```python -m pip install -r requirements.txt```

    2. ```python main.py```


**IF EVERYTHING WAS CONFIGUIRED CORRECTLY, IT SHOULD WORK, IF NOT, RAISE AN ISSUE ON THE GITHUB REPOSITORY.**

## Custom emojis

All emojis used by the bot have an `EMOJI_*_ID` entry in `.env.example`. Set the matching entry in `.env` to the numeric Discord emoji ID:

```dotenv
EMOJI_HOME_ID=123456789012345678
EMOJI_SHIELD_ID=123456789012345679
EMOJI_TIP_ID=123456789012345680
```

You can use emojis uploaded to the bot application's **Emojis** page in the Discord Developer Portal. The bot reads the IDs directly from `.env` and resolves application emoji names and animation details at startup. Server emojis must be accessible to the bot. Leave an ID blank to keep its default emoji. Restart the bot after changing `.env`.

## Webhook composer

Sign in to the dashboard, open a server you administer, and choose **Webhooks** in the sidebar.

1. Select an existing server webhook, create one with a channel and name, or paste a custom Discord webhook URL belonging to that server. Creating or selecting webhooks requires the bot's **View Channel** and **Manage Webhooks** permissions; a custom URL requires access to its channel.
2. Write your message and optionally override the webhook's display name and avatar for this send.
3. Add up to 10 embeds with titles, descriptions, colors, author details, images, thumbnails, footers, timestamps, and up to 25 fields per embed. The live preview follows your edits.
4. Click **Send to Discord** to send the current draft. The result links to the posted message. Each click sends a new message.

**Message JSON** imports and exports Discord message payloads (`content`, `embeds`, `username`, `avatar_url`, `tts`, and `silent`). The export excludes the webhook destination and token. Drafts and pasted webhook URLs stay in the open page's memory and clear on reload, server switch, or sign-out. Sending uses your current draft without saving dashboard settings. Mentions do not generate notifications. Discord's 2,000-character message and 6,000-character combined embed limits are checked before sending.

## How It Was Made and Problems Faced.

- It was made in VS Code ofcourse.

- One of the biggest problems I had faced when building this bot was that I had NO clue how to use the `discord.py` package with Python, since every Discord Bot I had ever made was purely vibe-coded.

- The easiest solution to that was to watch a video guide and get AI to make a small documentation for me, which is exactly what I did.


## Where AI was ACTUALLY used for the project.

- Well, I tried my best NOT to use AI, but in some aspects, I was forced to.

- The aspects in which I used AI for was:

    1. The improvement of Dashboard UI and CSS (it's very obvious) since I was previously using a free public template from the internet.

    2. The logic of few commands in Security.

    3. Some of the JavaScript handling for smooth dashboard experience.

    4. Some JSON logic.

    5. Logic for help command auto-detecting cogs and it's commands.

- Almost all other commands, logics and files was made by me and/or referred from the internet and not made by AI.

**Anyways,** screenshots:

![Customizable Ticket System](https://cdn.discordapp.com/attachments/1377616577880522825/1579207175371235509/image.png?ex=6b16feca&is=6b15ad4a&hm=445a0c60578b883b562045dd30b9aac20824a97d58ac98bc94b08ae6646b8977&)
-> Customizable Ticket System

![Interactive Dropdown Based Help Command](https://cdn.discordapp.com/attachments/1416091767589048474/1579207795323179148/image.png?ex=6b16ff5e&is=6b15adde&hm=bf23f813742a0aec7a96e23f1ac84568f6a8eb2e7185bb53cc21d653c4410b3b&)
-> Interactive Dropdown Based Help Command

![Customizable Dashboard Features](https://cdn.discordapp.com/attachments/1416091767589048474/1579208096323080284/image.png?ex=6b16ffa6&is=6b15ae26&hm=a4bb0aec68cbdbdc085478314a2787e3f2f1f5385490bf139da7088f12669091&)
-> Features you can customize through the dashboard.

AND MANY MORE!

**There are many more features coming."
