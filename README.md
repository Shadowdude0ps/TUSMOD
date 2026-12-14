# modbot

Discord moderation bot (cases, punishment forum, audit/message logs, language AutoMod).

## Run locally
```
pip install -r requirements.txt
cp .env.example .env     # fill in the values
python bot.py
```
Enable **Server Members Intent** and **Message Content Intent** in the Discord Developer Portal (Bot tab).

## Deploy: GitHub -> Render
1. Push this folder to a GitHub repo (`.env` and `*.db` are git-ignored).
2. In Render: **New > Blueprint**, pick the repo. `render.yaml` creates a Background Worker with a 1 GB disk.
3. Fill in the five secret env vars when prompted (DISCORD_TOKEN, GUILD_ID, PUNISHMENT_LOG_CHANNEL_ID, STAFF_LOGS_CHANNEL_ID, PUNISHMENT_FORUM_ID).
4. Deploy. Logs should show `Logged in as ...`.

The database and the editable `wordlist.txt` live on the disk (`DATA_DIR=/var/data`), so cases and `/automod add` changes survive redeploys. The `wordlist.txt` in the repo is only the first-run seed.
