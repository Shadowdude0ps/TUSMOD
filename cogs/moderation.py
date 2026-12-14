import asyncio
import datetime
import io
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import db
from casing import fmt_duration, lookup_name, record_case, rule_text, send_staff_log

DURATION_RE = re.compile(r"(\d+)\s*([smhdw])")
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


# ---------- helpers ----------
def parse_duration(text: str) -> Optional[int]:
    text = text.strip().lower()
    matches = DURATION_RE.findall(text)
    if not matches or DURATION_RE.sub("", text).strip():
        return None
    return sum(int(n) * UNITS[u] for n, u in matches) or None


def validate_reason(rule: str, note: Optional[str]) -> Optional[str]:
    if rule not in config.RULES:
        return f"Pick a rule from the list (or **{config.OTHER_RULE}** with a note)."
    if rule == config.OTHER_RULE and not (note and note.strip()):
        return "A note is required when the rule is **Other**."
    return None


def audit_reason(mod, rule, note) -> str:
    return f"{mod} | {rule_text({'rule': rule, 'note': note})}"[:512]


def check_hierarchy(interaction: discord.Interaction, target: discord.Member) -> Optional[str]:
    guild, mod = interaction.guild, interaction.user
    if target.id == mod.id:
        return "You can't do that to yourself."
    if target.id == guild.owner_id:
        return "You can't act on the server owner."
    if target.id == interaction.client.user.id:
        return "Nice try."
    if mod.id != guild.owner_id and target.top_role >= mod.top_role:
        return "You can't act on someone at or above your top role."
    if target.top_role >= guild.me.top_role:
        return "I can't act on someone at or above my top role."
    return None


async def say(interaction: discord.Interaction, message: str):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


async def dm_user(user, guild, verb, rule, note, duration=None):
    embed = discord.Embed(title=f"You have been {verb} {guild.name}", color=0xE74C3C)
    embed.add_field(name="Reason", value=rule_text({"rule": rule, "note": note})[:1024], inline=False)
    if duration:
        embed.add_field(name="Duration", value=fmt_duration(duration))
    try:
        await user.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass  # DMs closed


async def rule_autocomplete(interaction: discord.Interaction, current: str):
    matches = [r for r in config.RULES if current.lower() in r.lower()]
    return [app_commands.Choice(name=r[:100], value=r[:100]) for r in matches[:25]]


class ConfirmView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.author_id = author_id
        self.value: Optional[bool] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This isn't for you.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm ban", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = False
        await interaction.response.defer()
        self.stop()


# ---------- cog ----------
class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.tempban_loop.start()

    async def cog_unload(self):
        self.tempban_loop.cancel()

    # --- warn ---
    @app_commands.command(name="warn", description="Warn a member")
    @app_commands.describe(member="Who to warn", rule="Rule broken", note="Extra details (required for Other)")
    @app_commands.autocomplete(rule=rule_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warn(self, interaction: discord.Interaction, member: discord.Member, rule: str,
                   note: Optional[app_commands.Range[str, 1, 500]] = None):
        err = validate_reason(rule, note) or check_hierarchy(interaction, member)
        if err:
            return await say(interaction, err)
        await interaction.response.defer(ephemeral=True)
        await dm_user(member, interaction.guild, "warned in", rule, note)
        case_id = await record_case(interaction.guild, user_id=member.id, username=member.name,
                                    moderator_id=interaction.user.id, action="warn", rule=rule, note=note)
        await say(interaction, f"Warned **{member}** (case #{case_id}).")

    # --- timeout ---
    @app_commands.command(name="timeout", description="Timeout a member")
    @app_commands.describe(member="Who to timeout", duration="e.g. 10m, 2h, 1d12h (max 28d)",
                           rule="Rule broken", note="Extra details (required for Other)")
    @app_commands.autocomplete(rule=rule_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, duration: str, rule: str,
                      note: Optional[app_commands.Range[str, 1, 500]] = None):
        seconds = parse_duration(duration)
        if not seconds or seconds > 28 * 86400:
            return await say(interaction, "Invalid duration. Use something like `30m`, `2h` or `1d12h` (max 28d).")
        err = validate_reason(rule, note) or check_hierarchy(interaction, member)
        if err:
            return await say(interaction, err)
        await interaction.response.defer(ephemeral=True)
        await dm_user(member, interaction.guild, "timed out in", rule, note, seconds)
        try:
            await member.timeout(datetime.timedelta(seconds=seconds), reason=audit_reason(interaction.user, rule, note))
        except discord.HTTPException as e:
            return await say(interaction, f"Failed to timeout: {e}")
        case_id = await record_case(interaction.guild, user_id=member.id, username=member.name,
                                    moderator_id=interaction.user.id, action="timeout", rule=rule,
                                    note=note, duration=seconds)
        await say(interaction, f"Timed out **{member}** for {fmt_duration(seconds)} (case #{case_id}).")

    # --- untimeout ---
    @app_commands.command(name="untimeout", description="Remove a member's timeout")
    @app_commands.describe(member="Who to untimeout", reason="Why the timeout is being removed")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.checks.has_permissions(moderate_members=True)
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member,
                        reason: app_commands.Range[str, 3, 500]):
        err = check_hierarchy(interaction, member)
        if err:
            return await say(interaction, err)
        await interaction.response.defer(ephemeral=True)
        try:
            await member.timeout(None, reason=f"{interaction.user} | {reason}"[:512])
        except discord.HTTPException as e:
            return await say(interaction, f"Failed: {e}")
        case_id = await record_case(interaction.guild, user_id=member.id, username=member.name,
                                    moderator_id=interaction.user.id, action="untimeout", note=reason)
        await say(interaction, f"Removed timeout from **{member}** (case #{case_id}).")

    # --- kick ---
    @app_commands.command(name="kick", description="Kick a member")
    @app_commands.describe(member="Who to kick", rule="Rule broken", note="Extra details (required for Other)")
    @app_commands.autocomplete(rule=rule_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    @app_commands.checks.has_permissions(kick_members=True)
    async def kick(self, interaction: discord.Interaction, member: discord.Member, rule: str,
                   note: Optional[app_commands.Range[str, 1, 500]] = None):
        err = validate_reason(rule, note) or check_hierarchy(interaction, member)
        if err:
            return await say(interaction, err)
        await interaction.response.defer(ephemeral=True)
        await dm_user(member, interaction.guild, "kicked from", rule, note)
        try:
            await member.kick(reason=audit_reason(interaction.user, rule, note))
        except discord.HTTPException as e:
            return await say(interaction, f"Failed to kick: {e}")
        case_id = await record_case(interaction.guild, user_id=member.id, username=member.name,
                                    moderator_id=interaction.user.id, action="kick", rule=rule, note=note)
        await say(interaction, f"Kicked **{member}** (case #{case_id}).")

    # --- ban ---
    @app_commands.command(name="ban", description="Ban a user (permanent, or temporary with a duration)")
    @app_commands.describe(user="Who to ban (works for people not in the server)", rule="Rule broken",
                           note="Extra details (required for Other)", duration="Optional, e.g. 7d for a temp ban",
                           delete_days="Days of their messages to delete (0-7)")
    @app_commands.autocomplete(rule=rule_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    async def ban(self, interaction: discord.Interaction, user: discord.User, rule: str,
                  note: Optional[app_commands.Range[str, 1, 500]] = None, duration: Optional[str] = None,
                  delete_days: app_commands.Range[int, 0, 7] = 0):
        err = validate_reason(rule, note)
        seconds = None
        if not err and duration:
            seconds = parse_duration(duration)
            if not seconds:
                err = "Invalid duration. Use something like `7d`, `12h` or `1w2d`."
        member = interaction.guild.get_member(user.id)
        if not err and member:
            err = check_hierarchy(interaction, member)
        elif not err and user.id == interaction.user.id:
            err = "You can't do that to yourself."
        if err:
            return await say(interaction, err)
        await interaction.response.defer(ephemeral=True)
        if member:
            await dm_user(member, interaction.guild, "banned from", rule, note, seconds)
        try:
            await interaction.guild.ban(user, reason=audit_reason(interaction.user, rule, note),
                                        delete_message_seconds=delete_days * 86400)
        except discord.HTTPException as e:
            return await say(interaction, f"Failed to ban: {e}")
        case_id = await record_case(interaction.guild, user_id=user.id, username=user.name,
                                    moderator_id=interaction.user.id, action="ban", rule=rule,
                                    note=note, duration=seconds)
        if seconds:
            await db.add_temp_ban(user.id, int(time.time()) + seconds, case_id)
        await say(interaction, f"Banned **{user}** (case #{case_id}).")

    # --- unban ---
    @app_commands.command(name="unban", description="Unban a user by ID")
    @app_commands.describe(user_id="The user's Discord ID", reason="Why they're being unbanned")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    async def unban(self, interaction: discord.Interaction, user_id: str, reason: app_commands.Range[str, 3, 500]):
        if not user_id.strip().isdigit():
            return await say(interaction, "That doesn't look like a user ID.")
        uid = int(user_id.strip())
        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.guild.unban(discord.Object(id=uid), reason=f"{interaction.user} | {reason}"[:512])
        except discord.NotFound:
            return await say(interaction, "That user isn't banned.")
        except discord.HTTPException as e:
            return await say(interaction, f"Failed to unban: {e}")
        await db.remove_temp_ban(uid)
        case_id = await record_case(interaction.guild, user_id=uid, username=await lookup_name(self.bot, uid),
                                    moderator_id=interaction.user.id, action="unban", note=reason)
        await say(interaction, f"Unbanned `{uid}` (case #{case_id}).")

    # --- purge ---
    @app_commands.command(name="purge", description="Bulk-delete recent messages")
    @app_commands.describe(amount="How many recent messages to scan (1-500)", reason="Why you're purging",
                           user="Only delete this user's messages", channel="Defaults to this channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.checks.has_permissions(manage_messages=True)
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 500],
                    reason: app_commands.Range[str, 3, 200], user: Optional[discord.User] = None,
                    channel: Optional[discord.TextChannel] = None):
        channel = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)
        self.bot.purging_channels.add(channel.id)
        try:
            check = (lambda m: m.author.id == user.id) if user else (lambda m: True)
            deleted = await channel.purge(limit=amount, check=check, reason=f"{interaction.user} | {reason}"[:512])
        except discord.HTTPException as e:
            return await say(interaction, f"Purge failed: {e}")
        finally:
            asyncio.create_task(self._unsuppress(channel.id))

        lines = []
        for m in sorted(deleted, key=lambda m: m.created_at):
            atts = " ".join(a.url for a in m.attachments)
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M:%S} UTC] {m.author} ({m.author.id}): {m.content} {atts}".rstrip())
        file = discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"purge-{channel.id}.txt")
        embed = discord.Embed(title="🧹 Messages Purged", color=0x95A5A6, timestamp=discord.utils.utcnow())
        embed.add_field(name="Moderator", value=interaction.user.mention)
        embed.add_field(name="Channel", value=channel.mention)
        embed.add_field(name="Deleted", value=f"{len(deleted)} (scanned {amount})")
        if user:
            embed.add_field(name="Filter", value=f"{user.mention} ({user.id})")
        embed.add_field(name="Reason", value=reason, inline=False)
        await send_staff_log(self.bot, embed, file)
        await say(interaction, f"Deleted {len(deleted)} messages.")

    async def _unsuppress(self, channel_id: int):
        await asyncio.sleep(5)
        self.bot.purging_channels.discard(channel_id)

    # --- massban ---
    @app_commands.command(name="massban", description="Ban many user IDs at once (asks for confirmation)")
    @app_commands.describe(user_ids="IDs separated by spaces, commas or new lines (max 100)", rule="Rule broken",
                           note="Extra details (required for Other)")
    @app_commands.autocomplete(rule=rule_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.checks.has_permissions(ban_members=True)
    async def massban(self, interaction: discord.Interaction, user_ids: str, rule: str,
                      note: Optional[app_commands.Range[str, 1, 500]] = None):
        err = validate_reason(rule, note)
        ids = list(dict.fromkeys(int(i) for i in re.findall(r"\d{17,20}", user_ids)))
        if not err and not ids:
            err = "I couldn't find any user IDs in that."
        if not err and len(ids) > 100:
            err = "Max 100 IDs per massban."
        if err:
            return await say(interaction, err)

        targets, skipped = [], []
        for uid in ids:
            member = interaction.guild.get_member(uid)
            problem = check_hierarchy(interaction, member) if member else (
                "that's you" if uid == interaction.user.id else None)
            (skipped.append(f"`{uid}`: {problem}") if problem else targets.append(uid))
        if not targets:
            return await say(interaction, "Nothing to ban:\n" + "\n".join(skipped[:10]))

        text = f"About to ban **{len(targets)}** accounts.\n**Reason:** {rule_text({'rule': rule, 'note': note})}"
        if skipped:
            text += f"\n\nSkipped {len(skipped)}:\n" + "\n".join(skipped[:10])
        view = ConfirmView(interaction.user.id)
        await interaction.response.send_message(text, view=view, ephemeral=True)
        await view.wait()
        if not view.value:
            return await interaction.edit_original_response(content="Cancelled.", view=None)

        await interaction.edit_original_response(content=f"Banning {len(targets)} accounts...", view=None)
        done, failed = [], []
        for uid in targets:
            try:
                member = interaction.guild.get_member(uid)
                if member:
                    await dm_user(member, interaction.guild, "banned from", rule, note)
                await interaction.guild.ban(discord.Object(id=uid), reason=audit_reason(interaction.user, rule, note))
                case_id = await record_case(interaction.guild, user_id=uid, username=await lookup_name(self.bot, uid),
                                            moderator_id=interaction.user.id, action="ban", rule=rule, note=note)
                done.append(case_id)
            except discord.HTTPException as e:
                failed.append(f"`{uid}` ({e.status})")
            await asyncio.sleep(1.5)  # stay well inside rate limits (each ban also makes a forum post)

        summary = f"Banned {len(done)}/{len(targets)}."
        if done:
            summary += f" Cases #{min(done)}-#{max(done)}."
        if failed:
            summary += "\nFailed: " + ", ".join(failed[:15])
        await interaction.edit_original_response(content=summary)

    # --- temp-ban expiry ---
    @tasks.loop(minutes=1)
    async def tempban_loop(self):
        guild = self.bot.get_guild(config.GUILD_ID)
        if not guild:
            return
        for row in await db.due_temp_bans(int(time.time())):
            uid = row["user_id"]
            try:
                await guild.unban(discord.Object(id=uid), reason="Temporary ban expired")
            except discord.NotFound:
                pass
            except discord.HTTPException:
                continue  # try again next minute
            await db.remove_temp_ban(uid)
            await record_case(guild, user_id=uid, username=await lookup_name(self.bot, uid),
                              moderator_id=self.bot.user.id, action="unban",
                              note=f"Temporary ban expired (case #{row['case_id']})")

    @tempban_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Moderation(bot))
