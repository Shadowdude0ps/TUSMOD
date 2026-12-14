"""Vulgar-language filter. Only does language (profanity + slurs); no spam/link/caps filtering."""
import datetime
import logging
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
import db
from automod_core import Matcher
from casing import record_case, send_staff_log
from cogs.moderation import dm_user

log = logging.getLogger(__name__)
WORDLIST = config.WORDLIST_PATH

# category -> the matching rule name on your Trello board
CATEGORY_RULE = {
    "vulgar": "Inappropriate Behavior",
    "racial": "Racism & Discrimination",
    "homophobic": "Homophobic Behavior",
}
SEVERE = ("racial", "homophobic")


def trunc(text: str, limit: int = 900) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


class AutoMod(commands.Cog):
    automod = app_commands.Group(
        name="automod", description="Language filter settings", guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot):
        self.bot = bot
        self.matcher = Matcher(WORDLIST)

    # ---------- scanning ----------
    def exempt(self, member: discord.Member, channel) -> bool:
        if not config.AUTOMOD_ENABLED or member.bot:
            return True
        ids = {channel.id, getattr(channel, "parent_id", None)}
        if ids & set(config.AUTOMOD_EXEMPT_CHANNEL_IDS):
            return True
        if config.AUTOMOD_EXEMPT_MODS:
            p = member.guild_permissions
            if p.administrator or p.manage_messages or p.moderate_members:
                return True
        return any(r.id in config.AUTOMOD_EXEMPT_ROLE_IDS for r in member.roles)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.guild.id != config.GUILD_ID or message.author.bot:
            return
        await self.process(message.channel, message.author, message.content, message)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        # Edits are scanned too, otherwise "send clean, edit dirty" is a trivial bypass.
        if payload.guild_id != config.GUILD_ID or "content" not in payload.data:
            return
        author = payload.data.get("author") or {}
        if author.get("bot") or not author.get("id"):
            return
        guild = self.bot.get_guild(payload.guild_id)
        member = guild.get_member(int(author["id"])) if guild else None
        channel = guild.get_channel_or_thread(payload.channel_id) if guild else None
        if member is None or channel is None:
            return
        await self.process(channel, member, payload.data["content"], channel.get_partial_message(payload.message_id))

    async def process(self, channel, author, content: str, message):
        if not content or not isinstance(author, discord.Member) or self.exempt(author, channel):
            return
        hits = [h for h in self.matcher.find(content) if h.category in config.AUTOMOD_CATEGORIES]
        if not hits:
            return
        cats = {h.category for h in hits}
        category = next(c for c in ("racial", "homophobic", "vulgar") if c in cats)
        severe = category in SEVERE

        self.bot.suppressed_deletes.add(message.id)
        try:
            await message.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            log.warning("AutoMod could not delete message %s", message.id, exc_info=True)

        try:
            await channel.send(f"{author.mention} that language isn't allowed here.", delete_after=8,
                               allowed_mentions=discord.AllowedMentions(users=[author]))
        except discord.HTTPException:
            pass

        outcome = await self.punish(author, category, severe)
        await self.alert(channel, author, content, hits, category, severe, outcome)

    # ---------- punishment ----------
    async def _timeout(self, member: discord.Member, seconds: int, reason: str) -> bool:
        try:
            await member.timeout(datetime.timedelta(seconds=seconds), reason=reason)
            return True
        except discord.HTTPException:
            log.warning("AutoMod could not timeout %s", member.id, exc_info=True)
            return False

    async def punish(self, member: discord.Member, category: str, severe: bool) -> str:
        guild, rule = member.guild, CATEGORY_RULE[category]
        note = f"AutoMod: {category} language"
        me = self.bot.user.id
        if severe:
            seconds = config.AUTOMOD_SEVERE_TIMEOUT_SECONDS
            await dm_user(member, guild, "timed out in", rule, note, seconds)
            if not await self._timeout(member, seconds, f"AutoMod | {note}"):
                return "Message deleted. **Could not time out** (role hierarchy?). Needs mod review."
            case_id = await record_case(guild, user_id=member.id, username=member.name, moderator_id=me,
                                        action="timeout", rule=rule, note=f"{note} (pending staff review)", duration=seconds)
            return f"Message deleted, timed out ({seconds // 60}m), case #{case_id}. **Needs mod review.**"

        await dm_user(member, guild, "warned in", rule, note)
        case_id = await record_case(guild, user_id=member.id, username=member.name, moderator_id=me,
                                    action="warn", rule=rule, note=note)
        since = int(time.time()) - config.AUTOMOD_STRIKE_WINDOW_DAYS * 86400
        count = await db.count_cases(member.id, "warn", since)
        outcome = f"Message deleted, warning #{count} (case #{case_id})."
        if count and count % 3 == 0:  # "Three Warnings = One Strike"
            seconds = config.AUTOMOD_STRIKE_TIMEOUT_SECONDS
            if await self._timeout(member, seconds, "AutoMod | 3 warnings = 1 strike"):
                strike_case = await record_case(guild, user_id=member.id, username=member.name, moderator_id=me,
                                                action="timeout", rule=rule, duration=seconds,
                                                note="AutoMod: 3 warnings = 1 strike")
                outcome += f" **Strike**: {seconds // 60}m timeout (case #{strike_case})."
        return outcome

    async def alert(self, channel, author, content, hits, category, severe, outcome):
        embed = discord.Embed(title="🤬 AutoMod removed a message", color=0xE74C3C if severe else 0xE67E22,
                              timestamp=discord.utils.utcnow())
        embed.add_field(name="Member", value=f"{author.mention} ({author.id})")
        embed.add_field(name="Channel", value=channel.mention)
        embed.add_field(name="Category", value=category)
        matched = ", ".join(sorted({f"`{h.text}`" for h in hits}))
        embed.add_field(name="Matched as", value=trunc(matched, 300), inline=False)
        body = trunc(content)
        embed.add_field(name="Message", value=f"||{body}||" if severe else body, inline=False)
        embed.add_field(name="Result", value=outcome, inline=False)
        ping = None
        mentions = None
        if severe and config.AUTOMOD_ALERT_ROLE_ID:
            ping = f"<@&{config.AUTOMOD_ALERT_ROLE_ID}> a slur was caught, please review."
            mentions = discord.AllowedMentions(roles=[discord.Object(id=config.AUTOMOD_ALERT_ROLE_ID)])
        await send_staff_log(self.bot, embed, content=ping, mentions=mentions)

    # ---------- admin commands ----------
    @automod.command(name="test", description="See whether a piece of text would be blocked (only you see the result)")
    @app_commands.describe(text="Try a bypass attempt")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def test(self, interaction: discord.Interaction, text: str):
        normalized, hits = self.matcher.explain(text)
        hits = [h for h in hits if h.category in config.AUTOMOD_CATEGORIES]
        if hits:
            lines = "\n".join(f"• `{h.category}` matched as `{h.text}`" for h in hits[:10])
            msg = f"**Blocked.**\n{lines}"
        else:
            msg = "**Not blocked.**"
        await interaction.response.send_message(f"{msg}\nNormalized as: `{trunc(normalized, 300)}`", ephemeral=True)

    @automod.command(name="add", description="Add a word to the blocklist")
    @app_commands.describe(word="Letters only. Spaces, symbols, repeats and leetspeak are handled automatically",
                           category="Which rule it counts as",
                           embedded="Also block it inside longer words (use for long, unambiguous words)")
    @app_commands.choices(category=[
        app_commands.Choice(name="Vulgar / profanity", value="vulgar"),
        app_commands.Choice(name="Racial slur", value="racial"),
        app_commands.Choice(name="Homophobic slur", value="homophobic"),
    ])
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add(self, interaction: discord.Interaction, word: app_commands.Range[str, 2, 40],
                  category: app_commands.Choice[str], embedded: bool = False):
        ok = self.matcher.add(category.value, word, embedded)
        await interaction.response.send_message("Added." if ok else "That word isn't valid.", ephemeral=True)

    @automod.command(name="allow", description="Whitelist a word that gets blocked by mistake")
    @app_commands.describe(word="The innocent word")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def allow(self, interaction: discord.Interaction, word: app_commands.Range[str, 2, 40]):
        ok = self.matcher.allow_word(word)
        await interaction.response.send_message("Allowed." if ok else "That word isn't valid.", ephemeral=True)

    @automod.command(name="remove", description="Remove a word from the blocklist (or the allow-list)")
    @app_commands.describe(word="The word to remove")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove(self, interaction: discord.Interaction, word: app_commands.Range[str, 2, 40]):
        ok = self.matcher.remove(word)
        await interaction.response.send_message("Removed." if ok else "That word isn't on any list.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(AutoMod(bot))
