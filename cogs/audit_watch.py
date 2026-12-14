"""Logs kicks/bans/unbans/timeouts done manually in Discord (not through this bot)."""
import discord
from discord.ext import commands

import config
from casing import lookup_name, record_case


class AuditWatch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        if entry.guild.id != config.GUILD_ID or entry.user is None or entry.target is None:
            return
        if entry.user.id == self.bot.user.id or entry.user.id in config.IGNORED_AUDIT_USER_IDS:
            return  # our own actions are already logged by the commands

        A = discord.AuditLogAction
        duration = None
        if entry.action == A.kick:
            action = "kick"
        elif entry.action == A.ban:
            action = "ban"
        elif entry.action == A.unban:
            action = "unban"
        elif entry.action == A.member_update and hasattr(entry.after, "timed_out_until"):
            until = entry.after.timed_out_until
            if until:
                action = "timeout"
                duration = max(int((until - discord.utils.utcnow()).total_seconds()), 1)
            else:
                action = "untimeout"
        else:
            return

        target_id = entry.target.id
        name = getattr(entry.target, "name", None) or await lookup_name(self.bot, target_id)
        await record_case(
            entry.guild, user_id=target_id, username=name, moderator_id=entry.user.id,
            action=action, rule=config.OTHER_RULE, note=entry.reason, duration=duration, auto=True,
        )


async def setup(bot):
    await bot.add_cog(AuditWatch(bot))
