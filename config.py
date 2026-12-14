import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Where the database and the editable wordlist live. Locally this is the project folder;
# on Render, point DATA_DIR at the persistent disk mount (e.g. /var/data) so they survive redeploys.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = str(DATA_DIR / "modbot.db")
WORDLIST_PATH = DATA_DIR / "wordlist.txt"
if not WORDLIST_PATH.exists():  # first run: seed from the wordlist shipped in the repo
    shutil.copy(BASE_DIR / "wordlist.txt", WORDLIST_PATH)

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])
PUNISHMENT_LOG_CHANNEL_ID = int(os.environ["PUNISHMENT_LOG_CHANNEL_ID"])
STAFF_LOGS_CHANNEL_ID = int(os.environ["STAFF_LOGS_CHANNEL_ID"])
PUNISHMENT_FORUM_ID = int(os.environ["PUNISHMENT_FORUM_ID"])

# Rules shown in the autocomplete dropdown (the "Discord Punishments" cards from your Trello board).
# Add the game rules here too if you want them selectable.
OTHER_RULE = "Other / no rule broken"
RULES = [
    "Cross-Server Drama",
    "National Security",
    "General Conduct",
    "Channel Misuse",
    "Abusing Moderation/HR Tickets",
    "Not Speaking English",
    "Misuse of Pings",
    "Aggressive Political Discussion",
    "Channel Spam/Flood",
    "Inappropriate Behavior",
    "Harassment",
    "Toxicity",
    "Mass Pings",
    "Public Advertising",
    "Avoiding Punishment",
    "Racism & Discrimination",
    "Homophobic Behavior",
    "Private Advertising",
    "Sexual Harassment",
    "Pornography",
    "Doxxing",
    OTHER_RULE,  # keep this one: a note is required when it is picked
]

# Forum tags applied automatically. Create tags with these names in the forum.
FORUM_TAGS = {"warn": "Warned", "timeout": "Timed out", "kick": "Kicked", "ban": "Banned"}

# Other bots/users whose audit-log actions should NOT be auto-logged (e.g. Quark's user ID)
IGNORED_AUDIT_USER_IDS: list[int] = []

MESSAGE_CACHE_DAYS = 14

# ---- AutoMod (vulgar language filter) ----
AUTOMOD_ENABLED = True
# Only these categories are enforced. "vulgar" (general swearing) is OFF; add it here to turn it on.
AUTOMOD_CATEGORIES = ("racial", "homophobic")
AUTOMOD_EXEMPT_MODS = True                 # members with Manage Messages / Moderate Members / Admin are ignored
AUTOMOD_EXEMPT_CHANNEL_IDS: list[int] = []  # channels (or forum/thread parents) the filter ignores
AUTOMOD_EXEMPT_ROLE_IDS: list[int] = []
AUTOMOD_ALERT_ROLE_ID = 0                  # role pinged in #staff-logs when a slur is caught (0 = no ping)
AUTOMOD_SEVERE_TIMEOUT_SECONDS = 3600      # slurs: delete + this timeout + staff alert (mods decide on ban)
AUTOMOD_STRIKE_TIMEOUT_SECONDS = 600       # 3 warnings = 1 strike = 10 minute timeout (matches your Trello ladder)
AUTOMOD_STRIKE_WINDOW_DAYS = 30            # warnings older than this don't count toward the 3
