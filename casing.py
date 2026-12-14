"""Shared case logic: formatting, the punishment log, the per-user forum, and the edit-reason button."""
import datetime
import logging

import discord

import config
import db

log = logging.getLogger(__name__)
NO_PINGS = discord.AllowedMentions.none()

ACTION_INFO = {
    "warn": ("Warning", "⚠️", 0xF1C40F),
    "timeout": ("Timeout", "🔇", 0xE67E22),
    "untimeout": ("Timeout Removed", "🔊", 0x2ECC71),
    "kick": ("Kick", "👢", 0xE67E22),
    "ban": ("Ban", "🔨", 0xE74C3C),
    "unban": ("Unban", "🔓", 0x2ECC71),
}


# ---------- formatting ----------
def fmt_duration(seconds) -> str:
    seconds = int(seconds or 0)
    parts = []
    for name, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            n, seconds = divmod(seconds, size)
            parts.append(f"{n}{name}")
    return " ".join(parts) or "0s"


def punishment_text(case: dict) -> str:
    action, dur = case["action"], case.get("duration")
    if action == "timeout":
        return f"Timeout ({fmt_duration(dur)})"
    if action == "ban":
        return f"Temporary ban ({fmt_duration(dur)})" if dur else "Ban (permanent)"
    return ACTION_INFO[action][0]


def rule_text(case: dict) -> str:
    rule, note = case["rule"], case.get("note")
    if rule == config.OTHER_RULE:
        return note or "[no reason provided]"
    return f"{rule} - {note}" if note else rule


def case_text(case: dict) -> str:
    return (
        f"**DISCORD USERNAME:** {case['username']}\n"
        f"**DISCORD ID:** {case['user_id']}\n"
        f"**RULE BROKEN:** {rule_text(case)}\n"
        f"**PUNISHMENT GIVEN:** {punishment_text(case)}\n"
        f"**ENFORCING MODERATOR:** <@{case['moderator_id']}>"
    )


def case_embed(case: dict) -> discord.Embed:
    title, emoji, color = ACTION_INFO[case["action"]]
    embed = discord.Embed(
        title=f"{emoji} {title}",
        description=case_text(case),
        color=color,
        timestamp=datetime.datetime.fromtimestamp(case["created_at"], datetime.timezone.utc),
    )
    footer = f"Case #{case['case_id']}"
    if case.get("auto_detected"):
        footer += " | detected from audit log"
    embed.set_footer(text=footer)
    return embed


def forum_text(case: dict) -> str:
    title = ACTION_INFO[case["action"]][0]
    return f"**Case #{case['case_id']} - {title}** | <t:{case['created_at']}:f>\n{case_text(case)}"


async def lookup_name(bot, user_id: int) -> str:
    user = bot.get_user(user_id)
    if user:
        return user.name
    try:
        return (await bot.fetch_user(user_id)).name
    except discord.HTTPException:
        return "unknown"


# ---------- forum ----------
async def _get_thread(guild: discord.Guild, thread_id: int):
    thread = guild.get_thread(thread_id)
    if thread:
        return thread
    try:
        channel = await guild.fetch_channel(thread_id)
    except (discord.NotFound, discord.Forbidden):
        return None
    return channel if isinstance(channel, discord.Thread) else None


def _tag_for(forum: discord.ForumChannel, action: str):
    wanted = config.FORUM_TAGS.get(action)
    if not wanted:
        return None
    for tag in forum.available_tags:
        if tag.name.lower() == wanted.lower():
            return tag
    return None


async def post_to_forum(guild: discord.Guild, case: dict):
    forum = guild.get_channel(config.PUNISHMENT_FORUM_ID)
    if not isinstance(forum, discord.ForumChannel):
        raise RuntimeError("PUNISHMENT_FORUM_ID is not a forum channel")
    text = forum_text(case)
    tag = _tag_for(forum, case["action"])

    thread = None
    thread_id = await db.get_thread(case["user_id"])
    if thread_id:
        thread = await _get_thread(guild, thread_id)

    if thread:
        if thread.archived:
            await thread.edit(archived=False)
        message = await thread.send(text, allowed_mentions=NO_PINGS)
        if tag and tag not in thread.applied_tags and len(thread.applied_tags) < 5:
            try:
                await thread.add_tags(tag)
            except discord.HTTPException:
                log.warning("Could not add forum tag", exc_info=True)
    else:
        created = await forum.create_thread(
            name=f"{case['username']} ({case['user_id']})"[:100],
            content=text,
            applied_tags=[tag] if tag else [],
            allowed_mentions=NO_PINGS,
        )
        thread, message = created.thread, created.message
        await db.set_thread(case["user_id"], thread.id)
    return thread.id, message.id


async def refresh_forum_message(guild: discord.Guild, case: dict) -> None:
    if not case.get("forum_thread_id") or not case.get("forum_message_id"):
        return
    thread = await _get_thread(guild, case["forum_thread_id"])
    if not thread:
        return
    try:
        msg = await thread.fetch_message(case["forum_message_id"])
        await msg.edit(content=forum_text(case), allowed_mentions=NO_PINGS)
    except discord.HTTPException:
        log.warning("Could not refresh forum message", exc_info=True)


# ---------- recording ----------
async def record_case(
    guild: discord.Guild,
    *,
    user_id: int,
    username: str,
    moderator_id: int,
    action: str,
    rule: str = config.OTHER_RULE,
    note: str | None = None,
    duration: int | None = None,
    auto: bool = False,
) -> int:
    case_id = await db.create_case(
        user_id=user_id, username=username, moderator_id=moderator_id, action=action,
        rule=rule, note=note, duration=duration, auto=auto,
    )
    case = await db.get_case(case_id)
    updates = {}

    channel = guild.get_channel(config.PUNISHMENT_LOG_CHANNEL_ID)
    if channel:
        content = None
        if auto and rule == config.OTHER_RULE and not note:
            content = f"<@{moderator_id}> this {action} was done outside the bot. Please click **Edit reason** and add one."
        msg = await channel.send(
            content=content,
            embed=case_embed(case),
            view=CaseView(),
            allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=moderator_id)]),
        )
        updates["log_message_id"] = msg.id

    try:
        thread_id, forum_msg_id = await post_to_forum(guild, case)
        updates.update(forum_thread_id=thread_id, forum_message_id=forum_msg_id)
    except Exception:
        log.exception("Forum post failed for case %s", case_id)

    await db.update_case(case_id, **updates)
    return case_id


async def send_staff_log(bot, embed: discord.Embed, file: discord.File | None = None,
                         content: str | None = None, mentions: discord.AllowedMentions | None = None) -> None:
    channel = bot.get_channel(config.STAFF_LOGS_CHANNEL_ID)
    if channel:
        await channel.send(content=content, embed=embed, file=file, allowed_mentions=mentions or NO_PINGS)


# ---------- "Edit reason" button ----------
class EditReasonModal(discord.ui.Modal, title="Edit case reason"):
    def __init__(self, case: dict):
        super().__init__()
        self.case_id = case["case_id"]
        self.rule = discord.ui.TextInput(label="Rule broken", default=case["rule"][:100], max_length=100)
        self.note = discord.ui.TextInput(
            label="Note", style=discord.TextStyle.paragraph, required=False,
            default=(case.get("note") or "")[:500], max_length=500,
        )
        self.add_item(self.rule)
        self.add_item(self.note)

    async def on_submit(self, interaction: discord.Interaction):
        await db.update_case(self.case_id, rule=self.rule.value.strip(), note=self.note.value.strip() or None)
        case = await db.get_case(self.case_id)
        await interaction.message.edit(content=None, embed=case_embed(case), view=CaseView())
        await refresh_forum_message(interaction.guild, case)
        await interaction.response.send_message(f"Case #{self.case_id} updated.", ephemeral=True)


class CaseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Edit reason", style=discord.ButtonStyle.primary, custom_id="case:edit_reason")
    async def edit_reason(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.moderate_members:
            return await interaction.response.send_message("You can't edit cases.", ephemeral=True)
        case = await db.get_case_by_log_message(interaction.message.id)
        if not case:
            return await interaction.response.send_message("Couldn't find this case in the database.", ephemeral=True)
        await interaction.response.send_modal(EditReasonModal(case))
