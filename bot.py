import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

import casing
import config
import db

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("modbot")


class ModBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True           # privileged: enable in the developer portal
        intents.message_content = True   # privileged: enable in the developer portal
        intents.moderation = True        # audit log + ban events
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.purging_channels: set[int] = set()
        self.suppressed_deletes: set[int] = set()  # messages AutoMod deleted (already logged)
        self.tree.on_error = self.on_tree_error

    async def setup_hook(self):
        await db.init(config.DB_PATH)
        self.add_view(casing.CaseView())
        for ext in ("cogs.moderation", "cogs.audit_watch", "cogs.logs", "cogs.automod"):
            await self.load_extension(ext)
        guild = discord.Object(id=config.GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def close(self):
        await super().close()
        await db.close()

    async def on_ready(self):
        log.info("Logged in as %s", self.user)

    async def on_tree_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            msg = "You don't have permission to use this command."
        else:
            log.exception("Command error", exc_info=error)
            msg = "Something went wrong running that command."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


async def main():
    bot = ModBot()
    async with bot:
        await bot.start(config.TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
