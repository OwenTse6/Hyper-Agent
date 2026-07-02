# AI Companion Bot

Ever wanted a Discord bot that actually feels like *your* assistant — not a generic chatbot? This is a fully self-hosted AI companion that runs entirely on your own machine using [Ollama](https://ollama.com), so your conversations never leave your computer.

You start from a blank slate and interview the bot to define its name, personality, and how it should talk to you. From there it builds up a persistent memory of your conversations, quietly learns your preferences over time, and checks in on you when you go idle — in whatever character voice you gave it. It can search the web for real-time information, read your clipboard when relevant, and even switch into a Socratic "rubber duck" mode that helps you think through problems instead of just handing you answers.

Everything — the personality, the memory, the heartbeat behaviour, the idle timing — is configurable through a single `.env` file and a profile folder. No cloud subscriptions, no data sent to third parties, no ads. Just a local model and a bot that feels like it's actually yours.

---

## Features

- **Profile system** — personality, soul traits, and memory are stored per-profile under `profiles/`
- **Rubber Duck mode** — toggleable Socratic mentoring that guides rather than answers directly (`!ducky`)
- **Clipboard injection** — automatically reads the user's clipboard when trigger phrases are detected (local machine only)
- **Preference memory** — passively detects and saves user preferences (units, coding language, timezone, etc.) across sessions
- **Web search** — routes factual/real-time queries through DuckDuckGo and Open-Meteo for weather
- **Idle heartbeat** — sends a configurable in-character check-in to `TARGET_USER_ID` after a period of inactivity
- **Server + DM compatible** — responds in DMs or when @mentioned in any guild channel

---

## Requirements

- Python 3.10+
- [Ollama](https://ollama.com) running locally with your chosen model pulled (default: `llama3.1`)
- A Discord bot token with **Message Content Intent** enabled

---

## Setup

**1. Clone and install dependencies**
```bash
git clone <your-repo-url>
cd <repo-folder>
pip install -r requirements.txt
```

**2. Configure environment**
```bash
cp env.example .env
```
Edit `.env` and fill in your values (see [Configuration](#configuration) below).

**3. Pull your Ollama model**
```bash
ollama pull llama3.1
```

**4. Run the bot**
```bash
python agent.py
```

---

## Configuration

All settings live in `.env`. Copy `env.example` to get started — **never commit your real `.env`**.

| Variable | Required | Default | Description |
|---|---|---|---|
| `DISCORD_BOT_TOKEN` | ✅ | — | Your bot token from the Discord Developer Portal |
| `TARGET_USER_ID` | ✅ | — | Discord user ID for DM heartbeats and single-user mode |
| `OLLAMA_MODEL` | | `llama3.1` | The Ollama model to use |
| `ACTIVE_PROFILE` | | `blank_slate` | Profile folder name under `profiles/` |
| `HEARTBEAT_PROMPT` | | `"The user has gone idle. Send a short, in-character check-in."` | Instruction injected when the bot sends an idle message — write this in-character for your persona |
| `IDLE_TIMEOUT_SECONDS` | | `120` | Seconds of inactivity before a heartbeat is triggered |
| `COOLDOWN_SECONDS` | | `300` | Minimum gap between heartbeat messages |

### Heartbeat customization

`HEARTBEAT_PROMPT` is the instruction your bot receives when generating an idle check-in. It runs through the full character system prompt, so you can write it to match any persona:

```env
# Friendly
HEARTBEAT_PROMPT="The user has gone quiet. Check in warmly and ask if they need anything."

# Snarky
HEARTBEAT_PROMPT="The user has vanished. Send a single dry, impatient one-liner."

# Minimal
HEARTBEAT_PROMPT="Say something brief to see if the user is still around."
```

---

## Project Structure

```
├── agent.py          # Main bot script
├── skills.py         # Utility skill modules (clipboard, etc.)
├── .env              # Your local secrets — never commit this
├── env.example       # Template for .env
├── requirements.txt
└── profiles/
    └── <profile-name>/
        ├── soul.json       # Personality traits and mood
        ├── system.txt      # Character system prompt
        ├── memory.md       # Long-term conversation log
        └── preferences.json
```

---

## Bot Commands

| Command | Description |
|---|---|
| `!ducky` | Toggle Rubber Duck (Socratic) mode on/off |
| `!clipboard` | Preview current clipboard contents |
| `!prefs` | Show saved user preferences |
| `!setpref <key> <value>` | Manually set a preference (e.g. `!setpref units celsius`) |

The bot responds to **DMs** and to **@mentions** in any server channel.

---

## Discord Developer Portal Setup

1. Go to [discord.com/developers](https://discord.com/developers/applications) and create an application
2. Under **Bot**, enable **Message Content Intent**
3. Copy your token into `.env` as `DISCORD_BOT_TOKEN`
4. Invite the bot to your server with at minimum the `bot` scope and `Send Messages`, `Read Message History` permissions

---

## Notes

- The clipboard skill reads from the **local machine running the bot**, not the Discord user's machine. It's designed for single-user self-hosted setups.
- Profile data in `profiles/*/memory.md` is gitignored by default to keep conversation history private.
