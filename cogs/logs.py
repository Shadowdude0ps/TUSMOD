"""Non-punishment logs (#staff-logs): edits, deletes, joins, leaves, nickname/role changes."""
import datetime
import io
import time

import discord
from discord.ext import commands, tasks

import config
import db
from casing import send_staff_log


def trunc(text, limit=1000) -> str:
    text = text or "*empty*"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def jump(guild_id, channel_id, message_id) -> str:
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


class Logs(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.prune.start()

    async def cog_unload(self):
        self.prune.cancel()

    @tasks.loop(hours=24)
    async def prune(self):
        await db.prune_messages(int(time.time()) - config.MESSAGE_CACHE_DAYS * 86400)

    @prune.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # ---- message cache ----
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.guild.id != config.GUILD_ID or message.author.bot:
            return
        atts = "\n".join(a.url for a in message.attachments)
        await db.cache_message(message.id, message.channel.id, message.author.id,
                               message.author.name, message.content, atts)

    # ---- edits ----
    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        if payload.guild_id != config.GUILD_ID or "content" not in payload.data:
            return
        author = payload.data.get("author") or {}
        if author.get("bot"):
            return
        new = payload.data["content"]
        old = await db.get_message(payload.message_id)
        if old and old["content"] == new:
            return
        if old:
            await db.update_message_content(payload.message_id, new)
        author_id = old["author_id"] if old else author.get("id")

        embed = discord.Embed(title="✏️ Message Edited", color=0x3498DB, timestamp=discord.utils.utcnow())
        embed.add_field(name="Before", value=trunc(old["content"]) if old else "*unknown (not cached)*", inline=False)
        embed.add_field(name="After", value=trunc(new), inline=False)
        embed.add_field(name="Author", value=f"<@{author_id}> ({author_id})" if author_id else "unknown")
        embed.add_field(name="Channel", value=f"<#{payload.channel_id}>")
        embed.add_field(name="Link", value=f"[Jump to message]({jump(payload.guild_id, payload.channel_id, payload.message_id)})")
        embed.set_footer(text=f"Message ID: {payload.message_id}")
        await send_staff_log(self.bot, embed)

    # ---- deletes ----
    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        if payload.guild_id != config.GUILD_ID or payload.channel_id in self.bot.purging_channels:
            return
        if payload.message_id in self.bot.suppressed_deletes:
            self.bot.suppressed_deletes.discard(payload.message_id)
            return  # AutoMod already logged this one
        row = await db.get_message(payload.message_id)
        if row is None:
            return  # never saw it (bot message or sent while offline)
        await db.delete_message(payload.message_id)

        embed = discord.Embed(title="🗑️ Message Deleted", description=trunc(row["content"], 4000),
                              color=0xE74C3C, timestamp=discord.utils.utcnow())
        embed.add_field(name="Author", value=f"<@{row['author_id']}> ({row['author_id']})")
        embed.add_field(name="Channel", value=f"<#{row['channel_id']}>")
        if row["attachments"]:
            embed.add_field(name="Attachments", value=trunc(row["attachments"]), inline=False)
        embed.set_footer(text=f"Message ID: {payload.message_id}")
        await send_staff_log(self.bot, embed)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        if payload.guild_id != config.GUILD_ID or payload.channel_id in self.bot.purging_channels:
            return
        lines = []
        for mid in sorted(payload.message_ids):
            row = await db.get_message(mid)
            if row:
                lines.append(f"[{mid}] {row['author_name']} ({row['author_id']}): {row['content']} {row['attachments']}".rstrip())
        embed = discord.Embed(title="🧹 Bulk Delete", color=0x95A5A6, timestamp=discord.utils.utcnow())
        embed.add_field(name="Channel", value=f"<#{payload.channel_id}>")
        embed.add_field(name="Messages", value=f"{len(payload.message_ids)} ({len(lines)} cached)")
        file = discord.File(io.BytesIO("\n".join(lines).encode()), filename="bulk-delete.txt") if lines else None
        await send_staff_log(self.bot, embed, file)

    # ---- members ----
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.guild.id != config.GUILD_ID:
            return
        embed = discord.Embed(title="📥 Member Joined", description=f"{member.mention} ({member})",
                              color=0x2ECC71, timestamp=discord.utils.utcnow())
        embed.add_field(name="Account created", value=discord.utils.format_dt(member.created_at, "R"))
        embed.set_footer(text=f"User ID: {member.id}")
        await send_staff_log(self.bot, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.guild.id != config.GUILD_ID:
            return
        roles = ", ".join(r.mention for r in member.roles[1:]) or "none"
        embed = discord.Embed(title="📤 Member Left", description=f"{member.mention} ({member})",
                              color=0x95A5A6, timestamp=discord.utils.utcnow())
        embed.add_field(name="Roles", value=trunc(roles), inline=False)
        embed.set_footer(text=f"User ID: {member.id}")
        await send_staff_log(self.bot, embed)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if after.guild.id != config.GUILD_ID:
            return
        embed = discord.Embed(title="👤 Member Updated", description=f"{after.mention} ({after})",
                              color=0x9B59B6, timestamp=discord.utils.utcnow())
        changed = False
        if before.nick != after.nick:
            embed.add_field(name="Nickname", value=f"{before.nick or '*none*'} → {after.nick or '*none*'}", inline=False)
            changed = True
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        if added:
            embed.add_field(name="Roles added", value=", ".join(r.mention for r in added), inline=False)
            changed = True
        if removed:
            embed.add_field(name="Roles removed", value=", ".join(r.mention for r in removed), inline=False)
            changed = True
        if changed:
            embed.set_footer(text=f"User ID: {after.id}")
            await send_staff_log(self.bot, embed)


async def setup(bot):
    await bot.add_cog(Logs(bot))
