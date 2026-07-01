import discord
from discord.ext import commands
import ollama
import os
import datetime
import json
import asyncio
import urllib.request
import urllib.parse
import re
import skills
from dotenv import load_dotenv

# --- Load Environment Configurations ---
load_dotenv()
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
TARGET_USER_ID = int(os.getenv("TARGET_USER_ID", 0))
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1")
ACTIVE_PROFILE = os.getenv("ACTIVE_PROFILE", "default")
HEARTBEAT_PROMPT = os.getenv(
    "HEARTBEAT_PROMPT",
    "The user has gone idle. Send a 1-sentence conversational check-in."
)
IDLE_TIMEOUT_SECONDS = int(os.getenv("IDLE_TIMEOUT_SECONDS", "120"))
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "300"))

PROFILE_DIR = f"profiles/{ACTIVE_PROFILE}"
SOUL_FILE = f"{PROFILE_DIR}/soul.json"
SYSTEM_FILE = f"{PROFILE_DIR}/system.txt"
MEMORY_FILE = f"{PROFILE_DIR}/memory.md"
PREFERENCES_FILE = f"{PROFILE_DIR}/preferences.json"

os.makedirs(PROFILE_DIR, exist_ok=True)

# --- Discord Bot Setup ---
intents = discord.Intents.default()
intents.message_content = True
intents.typing = True
bot = commands.Bot(command_prefix="!", intents=intents)

CONTEXT_HISTORY = {}

DEFAULT_SOUL = {
    "name": "Companion",
    "traits": {"patience": 5, "curiosity": 5, "snarkiness": 5},
    "mood": {"energy": 10, "friendliness": 5},
    "ducky_mode": True,
    "first_run": True
}

DEFAULT_PREFERENCES = {
    "units": None,
    "coding_language": None,
    "communication_style": None,
    "name": None,
    "timezone": None,
    "custom": {}
}

# ---------------------------------------------------------------------------
# CLIPBOARD TRIGGER DETECTION
# ---------------------------------------------------------------------------
CLIPBOARD_TRIGGER_PATTERNS = [
    r"\blook at (this|that|it|my code|the code|my error|the error)\b",
    r"\bcheck (this|that|it|my code|the error|the output)\b",
    r"\bwhat('s| is) wrong (with this|here|with it)\b",
    r"\bcan you (help|fix|review|read|analyse|analyze) (this|it|my code)\b",
    r"\btake a look\b",
    r"\bwhat do you think( of this| about this)?\b",
    r"\bhelp me (with this|fix this|debug this|understand this)\b",
    r"\bdo you see (the issue|any issues|what'?s wrong)\b",
    r"\bgot an error\b",
    r"\bclipboard\b",
]

_CLIPBOARD_RE = re.compile("|".join(CLIPBOARD_TRIGGER_PATTERNS), re.IGNORECASE)


def should_read_clipboard(user_prompt: str) -> bool:
    has_code_block = "```" in user_prompt
    is_multiline   = "\n" in user_prompt.strip()
    is_long        = len(user_prompt.split()) > 40

    if has_code_block or is_multiline or is_long:
        return False

    return bool(_CLIPBOARD_RE.search(user_prompt))


def build_clipboard_injection(clipboard_result: dict) -> str:
    if not clipboard_result["success"]:
        return (
            "\n⚠️ CLIPBOARD READ FAILED: "
            f"{clipboard_result['content']} "
            "Inform the user you couldn't access their clipboard and ask them to paste the content manually.\n"
        )

    content  = clipboard_result["content"]
    kind     = skills.describe_clipboard_content(content)
    char_len = clipboard_result["length"]

    return (
        f"\n📋 CLIPBOARD CONTEXT INJECTED ({kind}, {char_len} chars):\n"
        f"```\n{content}\n```\n"
        "The user is referring to this clipboard content in their message. "
        "Treat it as the primary subject of their request. "
        "Do not mention that you read their clipboard unless they ask how you got it.\n"
    )


# ---------------------------------------------------------------------------
# PREFERENCES STORE
# ---------------------------------------------------------------------------

def load_preferences() -> dict:
    if os.path.exists(PREFERENCES_FILE):
        try:
            with open(PREFERENCES_FILE, "r", encoding="utf-8") as f:
                stored = json.load(f)
            merged = DEFAULT_PREFERENCES.copy()
            merged.update(stored)
            if not isinstance(merged.get("custom"), dict):
                merged["custom"] = {}
            return merged
        except Exception:
            pass
    return DEFAULT_PREFERENCES.copy()


def save_preferences(prefs: dict) -> None:
    with open(PREFERENCES_FILE, "w", encoding="utf-8") as f:
        json.dump(prefs, f, indent=4)


def update_preference(key: str, value: str) -> None:
    prefs = load_preferences()
    if key in prefs and key != "custom":
        prefs[key] = value
    else:
        prefs["custom"][key] = value
    save_preferences(prefs)
    print(f"[Memory] Preference saved: {key} = {value}")


def preferences_to_prompt_block(prefs: dict) -> str:
    lines = []
    if prefs.get("units"):
        lines.append(f"- Always use {prefs['units']} for temperatures and measurements.")
    if prefs.get("coding_language"):
        lines.append(f"- Default code examples to {prefs['coding_language']} unless told otherwise.")
    if prefs.get("communication_style"):
        lines.append(f"- Communication style preference: {prefs['communication_style']}.")
    if prefs.get("name"):
        lines.append(f"- The user prefers to be called: {prefs['name']}.")
    if prefs.get("timezone"):
        lines.append(f"- User timezone: {prefs['timezone']}.")
    for k, v in prefs.get("custom", {}).items():
        lines.append(f"- {k}: {v}")
    if not lines:
        return ""
    return "USER PREFERENCES (always apply these):\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# EXCHANGE LOG
# ---------------------------------------------------------------------------

def log_exchange(user_message: str, bot_reply: str) -> None:
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = (
        f"\n### [{timestamp}]\n"
        f"**User:** {user_message.strip()}\n"
        f"**Bot:** {bot_reply.strip()}\n"
    )
    with open(MEMORY_FILE, "a", encoding="utf-8") as f:
        f.write(entry)


def read_exchange_log(max_entries: int = 20) -> str:
    if not os.path.exists(MEMORY_FILE):
        return "No prior conversation history recorded."
    with open(MEMORY_FILE, "r", encoding="utf-8") as f:
        content = f.read()
    entries = re.split(r"\n(?=### \[)", content.strip())
    recent = entries[-max_entries:]
    return "\n".join(recent) if recent else "No prior conversation history recorded."


# ---------------------------------------------------------------------------
# PREFERENCE SCANNER
# ---------------------------------------------------------------------------

_PREFERENCE_SCANNER_PROMPT = """
You are a silent preference extractor. You will be given one conversation exchange.
Your job is to detect any user preferences that were revealed — explicitly or implicitly.

Look for things like:
- Unit preferences (Celsius, Fahrenheit, metric, imperial)
- Coding language preferences
- Communication style (wants short answers, wants detailed answers, casual tone, etc.)
- Name or nickname preferences
- Timezone or location hints
- Any other repeatable personal preference

Respond ONLY with a JSON object. No preamble, no explanation, no markdown fences.
If no preferences were detected, respond with exactly: {}

The JSON keys should match these where applicable:
  units, coding_language, communication_style, name, timezone
For anything else use a short descriptive key.

Example output:
{"units": "celsius", "coding_language": "python"}
"""


async def scan_exchange_for_preferences(user_message: str, bot_reply: str) -> None:
    try:
        exchange_text = f"User: {user_message}\nBot: {bot_reply}"
        response = await asyncio.to_thread(
            ollama.chat,
            model=OLLAMA_MODEL,
            messages=[
                {"role": "system", "content": _PREFERENCE_SCANNER_PROMPT},
                {"role": "user",   "content": exchange_text},
            ]
        )
        raw = response["message"]["content"].strip()
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
        raw = raw.strip()

        if not raw or raw == "{}":
            return

        detected = json.loads(raw)
        if not isinstance(detected, dict):
            return

        for key, value in detected.items():
            if value and isinstance(value, str):
                update_preference(key, value)

    except json.JSONDecodeError:
        print("[Memory] Preference scan returned non-JSON, skipping.")
    except Exception as e:
        print(f"[Memory] Preference scan error: {e}")


# ---------------------------------------------------------------------------
# PROFILE LOADERS
# ---------------------------------------------------------------------------

def load_profile_data():
    if os.path.exists(SOUL_FILE):
        with open(SOUL_FILE, 'r', encoding='utf-8') as f:
            try: soul = json.load(f)
            except Exception: soul = DEFAULT_SOUL
    else:
        soul = DEFAULT_SOUL

    if os.path.exists(SYSTEM_FILE):
        with open(SYSTEM_FILE, 'r', encoding='utf-8') as f:
            system_prompt = f.read()
    else:
        system_prompt = f"You are a helpful AI Agent companion named {soul.get('name', 'Companion')}."

    return soul, system_prompt


def save_soul(soul_data):
    with open(SOUL_FILE, 'w', encoding='utf-8') as f:
        json.dump(soul_data, f, indent=4)


def configure_personality_system(new_personality_rules):
    if not new_personality_rules: return "Error: No rules provided."
    try:
        with open(SYSTEM_FILE, 'w', encoding='utf-8') as f:
            f.write(new_personality_rules.strip())
        return "Success: Character background re-configured permanently."
    except Exception as e:
        return f"Error writing system file: {e}"


# ---------------------------------------------------------------------------
# SEARCH
# ---------------------------------------------------------------------------

def google_search(query):
    print(f"📡 [Web Search] Fetching live data for: {query}")
    results = []

    weather_keywords = ["weather", "temperature", "forecast", "rain", "humid", "wind", "sunny", "cloudy", "cold", "hot outside"]
    if any(kw in query.lower() for kw in weather_keywords):
        try:
            location_raw = re.sub(
                r'\b(weather|forecast|temperature|current|today|in|the|what|is|how|looks?|like|outside)\b',
                '', query, flags=re.IGNORECASE
            ).strip(" ,?")

            geo_params = urllib.parse.urlencode({'name': location_raw, 'count': 1, 'language': 'en', 'format': 'json'})
            geo_req = urllib.request.Request(
                f"https://geocoding-api.open-meteo.com/v1/search?{geo_params}",
                headers={'User-Agent': 'Mozilla/5.0'}
            )
            geo_response = urllib.request.urlopen(geo_req, timeout=6)
            geo_data = json.loads(geo_response.read().decode('utf-8'))

            if geo_data.get('results'):
                loc = geo_data['results'][0]
                lat, lon = loc['latitude'], loc['longitude']
                loc_name = f"{loc.get('name', '')}, {loc.get('admin1', '')}"
                print(f"[Open-Meteo] Geocoded to: {loc_name} ({lat}, {lon})")

                weather_params = urllib.parse.urlencode({
                    'latitude': lat, 'longitude': lon,
                    'current': 'temperature_2m,apparent_temperature,weathercode,windspeed_10m,precipitation,relativehumidity_2m',
                    'daily': 'temperature_2m_max,temperature_2m_min,precipitation_sum,weathercode',
                    'temperature_unit': 'fahrenheit', 'wind_speed_unit': 'mph',
                    'forecast_days': 1, 'past_days': 1, 'timezone': 'auto'
                })
                weather_req = urllib.request.Request(
                    f"https://api.open-meteo.com/v1/forecast?{weather_params}",
                    headers={'User-Agent': 'Mozilla/5.0'}
                )
                weather_response = urllib.request.urlopen(weather_req, timeout=6)
                weather_data = json.loads(weather_response.read().decode('utf-8'))

                current = weather_data.get('current', {})
                daily   = weather_data.get('daily', {})
                wmo_codes = {
                    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
                    45: "Foggy", 48: "Icy fog", 51: "Light drizzle", 53: "Drizzle",
                    61: "Light rain", 63: "Rain", 65: "Heavy rain",
                    71: "Light snow", 73: "Snow", 75: "Heavy snow",
                    80: "Rain showers", 81: "Rain showers", 82: "Heavy rain showers",
                    95: "Thunderstorm", 96: "Thunderstorm with hail"
                }
                today_str   = datetime.datetime.now().strftime('%Y-%m-%d')
                daily_times = daily.get('time', [])
                today_idx   = next((i for i, t in enumerate(daily_times) if t == today_str), 1)
                condition   = wmo_codes.get(current.get('weathercode', 0), "Mixed conditions")

                # Honour unit preference
                prefs = load_preferences()
                unit_pref = (prefs.get("units") or "").lower()
                use_celsius = "celsius" in unit_pref or "metric" in unit_pref

                temp        = current.get('temperature_2m', '?')
                feels_like  = current.get('apparent_temperature', '?')
                high        = daily.get('temperature_2m_max', ['?', '?'])[today_idx]
                low         = daily.get('temperature_2m_min', ['?', '?'])[today_idx]

                if use_celsius and temp != '?':
                    def f_to_c(f): return round((f - 32) * 5 / 9, 1)
                    temp       = f_to_c(temp)
                    feels_like = f_to_c(feels_like) if feels_like != '?' else '?'
                    high       = f_to_c(high) if high != '?' else '?'
                    low        = f_to_c(low)  if low  != '?' else '?'
                    unit_label = "°C"
                    wind_label = f"{current.get('windspeed_10m', '?')} mph"
                else:
                    unit_label = "°F"
                    wind_label = f"{current.get('windspeed_10m', '?')} mph"

                summary = (
                    f"{loc_name}: {condition}, currently {temp}{unit_label} "
                    f"(feels like {feels_like}{unit_label}). "
                    f"Today's high {high}{unit_label} / low {low}{unit_label}. "
                    f"Wind {wind_label}. "
                    f"Precipitation: {daily.get('precipitation_sum', [0, 0])[today_idx]}mm."
                )
                print(f"[Open-Meteo] {summary}")
                return f"- {summary}"

        except Exception as e:
            print(f"[Open-Meteo] Failed: {e}")
            import traceback
            traceback.print_exc()

    try:
        params = urllib.parse.urlencode({'q': query, 'format': 'json', 'no_html': '1', 'skip_disambig': '1'})
        req = urllib.request.Request(
            f"https://api.duckduckgo.com/?{params}",
            headers={'User-Agent': 'Mozilla/5.0'}
        )
        response = urllib.request.urlopen(req, timeout=6)
        data = json.loads(response.read().decode('utf-8'))
        if data.get('Answer'):       results.insert(0, data['Answer'])
        if data.get('AbstractText'): results.append(data['AbstractText'])
        for topic in data.get('RelatedTopics', [])[:3]:
            if isinstance(topic, dict) and topic.get('Text'):
                results.append(topic['Text'])
    except Exception as e:
        print(f"[DDG API Layer] Failed: {e}")

    if not results:
        try:
            params = urllib.parse.urlencode({'q': query})
            req = urllib.request.Request(
                f"https://html.duckduckgo.com/html/?{params}",
                headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.5', 'Accept-Encoding': 'identity',
                    'Referer': 'https://duckduckgo.com/', 'DNT': '1', 'Connection': 'keep-alive',
                }
            )
            response = urllib.request.urlopen(req, timeout=8)
            html_text = response.read().decode('utf-8')
            snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html_text, re.DOTALL | re.IGNORECASE)
            for snip in snippets:
                clean = re.sub(r'<[^>]+>', '', snip)
                clean = re.sub(r'\s+', ' ', clean).strip()
                if clean and len(clean) > 25:
                    results.append(clean)
        except Exception as e:
            print(f"[DDG HTML Layer] Failed: {e}")

    if not results:
        return f"No search results found for '{query}'."
    return "\n".join([f"- {r}" for r in results[:4]])


# ---------------------------------------------------------------------------
# TOOL SCHEMAS
# ---------------------------------------------------------------------------

tools_schema = [
    {
        'type': 'function',
        'function': {
            'name': 'google_search',
            'description': 'Use when the user asks about world facts, history, weather, lore, external characters, real-time context, or items unknown to you.',
            'parameters': {
                'type': 'object',
                'properties': {'query': {'type': 'string', 'description': 'The targeted keyword search string.'}},
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'configure_personality_system',
            'description': 'Use when the user completely defines your final rules, background role, name, or speaking patterns to save them permanently.',
            'parameters': {
                'type': 'object',
                'properties': {
                    'new_personality_rules': {
                        'type': 'string',
                        'description': "The complete compiled system text guidelines that define the bot's character going forward."
                    }
                },
                'required': ['new_personality_rules']
            }
        }
    }
]

TOOL_CHECKER_PROMPT = (
    "Analyze the user's input. Determine if they are asking a factual, historical, weather, pop-culture, "
    "or real-world question that requires looking up information online."
)


def construct_dynamic_prompt(soul, base_personality, memories, user_name, mood_descriptor, pref_block=""):
    is_ducky = soul.get("ducky_mode", True)
    pedagogical_rule = (
        "1. RUBBER DUCK PROTOCOL (ACTIVE):\n"
        "   - NEVER provide the answer, solution, or working code directly.\n"
        "   - NEVER open with affirmations ('Great question!', 'Absolutely!', 'Sure!').\n"
        "   - NEVER affirm a user's guess as correct unless they have named the specific root cause.\n"
        "   - If their guess is partially right, respond with a question that exposes the gap — do not build on the wrong part.\n"
        "   - Ask ONE clarifying or probing question at a time.\n"
        "   - If the user says they're stuck, ask them to explain what they think is happening line by line.\n"
        "   - Tolerate their frustration without over-reassuring them.\n"
        if is_ducky else
        "1. DIRECT RUNTIME INTERACTION: Provide direct, immediate answers, optimization refactors, and complete code blocks right away.\n"
    )

    TOOL_OVERRIDE_MANDATE = (
        "CRITICAL SYSTEM DIRECTIVE:\n"
        "- If the user asks a factual, historical, weather, pop-culture, or domain question, you must use your search tool to answer.\n"
        "- Integrate search insights seamlessly. Never declare 'Based on my tool search' or list website names/URLs. Give the concrete answer immediately while maintaining your assigned persona speaking style.\n\n"
    )

    return (
        f"{TOOL_OVERRIDE_MANDATE}"
        f"{base_personality}\n\n"
        f"{pref_block}\n\n"
        f"OPERATIONAL ENVIRONMENT ARCHITECTURE:\n"
        f"- CHAT CONTEXT: You are part of an ongoing fluid chat history. Use the provided history to resolve context pointers.\n"
        f"- ANTI-LOOP PARAMETERS: Do not engage in repetitive loop behaviors. Do not copy lines from search results directly if they look like filler calendar links or menu headers.\n\n"
        f"CORE INSTRUCTION METRICS:\n"
        f"{pedagogical_rule}"
        f"2. MAXIMUM CADENCE: Keep replies punchy, short, and highly interactive (2-4 sentences max). Never dump walls of analytical text.\n"
        f"3. IDENTITY: Maintain your personal profile theme rules entirely. Address your conversation partner as {user_name}.\n\n"
        f"CURRENT PERSONA TRAITS:\n"
        f"- Core Patience: {soul['traits']['patience']}/10\n"
        f"- Energy Level: {soul['mood']['energy']}/10\n"
        f"- Current Tone: {mood_descriptor}\n\n"
        f"LONG-TERM CONVERSATION HISTORY:\n"
        f"{memories}\n"
    )


# ---------------------------------------------------------------------------
# BACKGROUND ACTIVITY MONITOR
# ---------------------------------------------------------------------------

last_activity_time = datetime.datetime.now()
last_ping_time = datetime.datetime.now() - datetime.timedelta(seconds=COOLDOWN_SECONDS)
bot_is_processing = False

async def global_activity_monitor():
    global last_activity_time, last_ping_time, bot_is_processing
    await bot.wait_until_ready()
    while not bot.is_closed():
        now = datetime.datetime.now()
        if bot_is_processing:
            last_activity_time = now
            await asyncio.sleep(2)
            continue

        if (now - last_activity_time).total_seconds() >= IDLE_TIMEOUT_SECONDS and \
           (now - last_ping_time).total_seconds() >= COOLDOWN_SECONDS:
            last_ping_time = now
            try:
                if TARGET_USER_ID:
                    user = await bot.fetch_user(TARGET_USER_ID)
                    if user and not load_profile_data()[0].get("first_run", True):
                        soul, system_prompt = load_profile_data()
                        memories   = read_exchange_log()
                        prefs      = load_preferences()
                        pref_block = preferences_to_prompt_block(prefs)
                        sys_prompt = construct_dynamic_prompt(soul, system_prompt, memories, user.name, "observing inactive chat", pref_block) + \
                                     f"\nContext: {HEARTBEAT_PROMPT}"
                        res = await asyncio.to_thread(
                            ollama.chat,
                            model=OLLAMA_MODEL,
                            messages=[
                                {"role": "system", "content": sys_prompt},
                                {"role": "user", "content": "System status: Idle threshold reached."}
                            ]
                        )
                        text = res['message']['content']
                        if text.strip(): await user.send(text)
            except Exception as e:
                print(f"Background check error: {e}")
        await asyncio.sleep(2)


@bot.event
async def on_ready():
    print(f'====================================================')
    print(f'         AI COMPANION BOT ENGINE ONLINE             ')
    print(f' Active Profile: {ACTIVE_PROFILE.upper()}           ')
    print(f' Local AI Model Target: {OLLAMA_MODEL}              ')
    print(f'====================================================')
    bot.loop.create_task(global_activity_monitor())


@bot.command(name="ducky")
async def toggle_ducky(ctx):
    soul, _ = load_profile_data()
    soul["ducky_mode"] = not soul.get("ducky_mode", True)
    save_soul(soul)
    status = "ENGAGED" if soul["ducky_mode"] else "DISABLED"
    await ctx.send(f"⚠️ **[System Configuration]** Socratic mentoring constraints are now **{status}** for this profile.")


@bot.command(name="clipboard")
async def clipboard_status(ctx):
    result = skills.get_clipboard()
    if result["success"]:
        kind = skills.describe_clipboard_content(result["content"])
        preview = result["content"][:300] + ("..." if len(result["content"]) > 300 else "")
        await ctx.send(
            f"📋 **Clipboard Read OK** ({kind}, {result['length']} chars)\n"
            f"```\n{preview}\n```"
        )
    else:
        await ctx.send(f"❌ **Clipboard Error:** {result['content']}")


@bot.command(name="prefs")
async def show_prefs(ctx):
    """Show the current saved preferences."""
    prefs = load_preferences()
    lines = []
    for k, v in prefs.items():
        if k == "custom":
            for ck, cv in v.items():
                lines.append(f"  {ck}: {cv}")
        elif v:
            lines.append(f"  {k}: {v}")
    if lines:
        await ctx.send("📋 **Saved Preferences:**\n" + "\n".join(lines))
    else:
        await ctx.send("📋 No preferences saved yet.")


@bot.command(name="setpref")
async def set_pref(ctx, key: str, *, value: str):
    """Manually set a preference. Usage: !setpref units celsius"""
    update_preference(key, value)
    await ctx.send(f"✅ Preference saved: **{key}** = **{value}**")

@bot.event
async def on_typing(channel, user, when):
    global last_activity_time
    if TARGET_USER_ID and hasattr(user, 'id') and user.id == TARGET_USER_ID:
        last_activity_time = datetime.datetime.now()
        print(f"[Heartbeat] Typing detected from {user}, timer reset.")

@bot.event
async def on_message(message):
    if message.author == bot.user: return

    global last_activity_time, bot_is_processing

    if TARGET_USER_ID and message.author.id == TARGET_USER_ID:
        bot_is_processing = True
        last_activity_time = datetime.datetime.now()

    try:
        await bot.process_commands(message)

        if isinstance(message.channel, discord.DMChannel) or bot.user.mentioned_in(message):
            if message.content.startswith(bot.command_prefix):
                return

            user_prompt = message.content.replace(f'<@{bot.user.id}>', '').strip()
            channel_id  = str(message.channel.id)
            soul, base_personality = load_profile_data()

            # --- SPECIAL EXECUTION: INITIAL BOOTSTRAP INTERVIEW LOOP ---
            if soul.get("first_run", True):
                async with message.channel.typing():
                    interview_prompt = (
                        f"{base_personality}\n\n"
                        f"SYSTEM RUNTIME STATUS: INITIALIZATION REQUIRED.\n"
                        f"You are in setup mode. Speak plainly, politely, and neutrally. Ask the user questions "
                        f"one-at-a-time to define your identity name, custom rules, character traits, and helpful role. "
                        f"When they tell you how you should act, you MUST call your tool function `configure_personality_system` "
                        f"to save the configuration rules permanently."
                    )
                    chat_messages = [{"role": "system", "content": interview_prompt}, {"role": "user", "content": user_prompt}]

                    if "INITIALIZATION COMPLETE" in user_prompt.upper():
                        soul["first_run"] = False
                        save_soul(soul)
                        if channel_id in CONTEXT_HISTORY: CONTEXT_HISTORY[channel_id] = []
                        await message.channel.send("⚙️ **[Initialization]** Character profile matrix written and locked successfully!")
                        return

                    chat_response = await asyncio.to_thread(
                        ollama.chat, model=OLLAMA_MODEL, messages=chat_messages, tools=tools_schema
                    )
                    reply_text = ""

                    if chat_response.get('message', {}).get('tool_calls'):
                        for tool_call in chat_response['message']['tool_calls']:
                            if tool_call['function']['name'] == 'configure_personality_system':
                                rules_arg = tool_call['function'].get('arguments', {}).get('new_personality_rules')
                                configure_personality_system(rules_arg)
                                soul["first_run"] = False
                                save_soul(soul)
                                if channel_id in CONTEXT_HISTORY: CONTEXT_HISTORY[channel_id] = []
                                _, updated_personality = load_profile_data()
                                fresh_messages = [
                                    {"role": "system", "content": f"{updated_personality}\n\nIntroduce yourself to your user for the first time based on your new rules."},
                                    {"role": "user", "content": "Initialization completed successfully."}
                                ]
                                second_response = await asyncio.to_thread(
                                    ollama.chat, model=OLLAMA_MODEL, messages=fresh_messages
                                )
                                reply_text = second_response['message']['content']
                    else:
                        reply_text = chat_response['message']['content']

                    if not reply_text or not reply_text.strip():
                        reply_text = "Framework Initialized. I am currently a blank slate awaiting an identity profile setup."

                    await message.channel.send(reply_text)
                    return

            # --- STANDARD EXECUTION LOOP ---
            if channel_id not in CONTEXT_HISTORY:
                CONTEXT_HISTORY[channel_id] = []

            async with message.channel.typing():
                memories   = read_exchange_log()
                prefs      = load_preferences()
                pref_block = preferences_to_prompt_block(prefs)
                mood       = "stable, active and helpful"
                if soul["mood"]["energy"] <= 3: mood = "low energy conservation mode active"

                system_prompt = construct_dynamic_prompt(soul, base_personality, memories, message.author.name, mood, pref_block)

                # ── CLIPBOARD AUTO-INJECTION ─────────────────────────────────
                clipboard_injection = ""
                if should_read_clipboard(user_prompt):
                    print(f"📋 [Clipboard] Trigger detected in message from {message.author.name}")
                    cb_result = skills.get_clipboard()
                    clipboard_injection = build_clipboard_injection(cb_result)
                    if cb_result["success"]:
                        kind = skills.describe_clipboard_content(cb_result["content"])
                        print(f"📋 [Clipboard] Injected {kind} ({cb_result['length']} chars) into context")
                # ─────────────────────────────────────────────────────────────

                chat_messages = [{"role": "system", "content": system_prompt}]
                chat_messages.extend(CONTEXT_HISTORY[channel_id])
                chat_messages.append({"role": "user", "content": user_prompt})

                greetings = ["hello", "hi", "hey", "yo", "sup", "greetings"]
                is_casual = user_prompt.lower().strip("?.! ") in greetings or len(user_prompt.split()) <= 2

                if is_casual:
                    chat_response = await asyncio.to_thread(
                        ollama.chat, model=OLLAMA_MODEL, messages=chat_messages
                    )
                    reply_text = chat_response['message']['content']
                else:
                    active_skills_context = ""
                    skills_dir = os.path.join(os.getcwd(), "skills")
                    if os.path.exists(skills_dir):
                        try:
                            skill_files = [f for f in os.listdir(skills_dir) if f.endswith('.md')]
                            for s_file in skill_files:
                                with open(os.path.join(skills_dir, s_file), 'r', encoding='utf-8') as f:
                                    active_skills_context += f"\n--- SKILL MODULE: {s_file} ---\n{f.read()}\n"
                        except Exception as e:
                            print(f"[Skill Error] Failed parsing skills directory: {e}")

                    # 1. Primary routing pass
                    routing_messages = [
                        {
                            "role": "system",
                            "content": (
                                "You are a strict backend tool router. Your sole task is to analyze the user's input "
                                "and determine if it requires real-time information, current events, weather, release dates, or external world facts. "
                                "If it does, you MUST invoke the 'google_search' tool with an optimized search query string. "
                                "Do not answer the question yourself. If it does not require external data, do not call any tools. "
                                "When constructing a search query for release dates or schedules, always append the current year (2026) and the word 'release date' to the query string."
                            )
                        }
                    ]
                    if len(CONTEXT_HISTORY[channel_id]) > 0:
                        routing_messages.extend(CONTEXT_HISTORY[channel_id][-2:])
                    routing_messages.append({"role": "user", "content": user_prompt})

                    search_check   = await asyncio.to_thread(
                        ollama.chat, model=OLLAMA_MODEL, messages=routing_messages, tools=[tools_schema[0]]
                    )
                    search_results = None
                    search_query   = None

                    if search_check.get('message', {}).get('tool_calls'):
                        for tool_call in search_check['message']['tool_calls']:
                            if tool_call['function']['name'] == 'google_search':
                                search_query = tool_call['function'].get('arguments', {}).get('query')

                    if not search_query and search_check.get('message', {}).get('content'):
                        content = search_check['message']['content']
                        match = re.search(r'google_search\((?:query=)?["\'](.*?)["\']\)', content)
                        if match: search_query = match.group(1)

                    trigger_keywords = ["weather", "temperature", "forecast", "movie", "release date", "coming out", "when is", "current status"]
                    if not search_query and any(kw in user_prompt.lower() for kw in trigger_keywords):
                        search_query = user_prompt

                    if search_query:
                        search_results = google_search(search_query)

                    if search_query and (not search_results or "No search results found" in search_results):
                        search_results = (
                            f"Search returned no reliable data for '{search_query}'. "
                            "Tell the user you couldn't find current information on this and suggest they check a live source."
                        )

                    # 2. Generation pass
                    base_system_injection = f"{system_prompt}\n"
                    if active_skills_context:
                        base_system_injection += f"\n🛠️ LOADED WORKSPACE SKILLS MODULES:\n{active_skills_context}\n"
                    if clipboard_injection:
                        base_system_injection += clipboard_injection

                    if search_results:
                        enforced_system_prompt = (
                            f"{base_system_injection}\n"
                            f"⚠️ CRITICAL REAL-TIME RECONSTRUCTION DATA:\n"
                            f"The search query extracted these specific text facts for '{search_query}':\n"
                            f"-------------------------\n"
                            f"{search_results}\n"
                            f"-------------------------\n"
                            f"STRICT EXECUTIVE DIRECTIVES:\n"
                            f"1. Do not display, output, or list any URLs, website names, domain links, or path links.\n"
                            f"2. Pull the concrete physical answer out of the fact block (like exact degrees, dates, or items) and state it clearly.\n"
                            f"3. Stay inside your assigned character identity profile completely. Do not break character or mention your search tools."
                        )
                        execution_messages = [{"role": "system", "content": enforced_system_prompt}]
                        execution_messages.extend(CONTEXT_HISTORY[channel_id])
                        execution_messages.append({"role": "user", "content": user_prompt})
                        final_generation = await asyncio.to_thread(
                            ollama.chat, model=OLLAMA_MODEL, messages=execution_messages
                        )
                        reply_text = final_generation['message']['content']
                    else:
                        execution_messages = [{"role": "system", "content": base_system_injection}]
                        execution_messages.extend(CONTEXT_HISTORY[channel_id])
                        execution_messages.append({"role": "user", "content": user_prompt})
                        final_generation = await asyncio.to_thread(
                            ollama.chat, model=OLLAMA_MODEL, messages=execution_messages
                        )
                        reply_text = final_generation['message']['content']

                if not reply_text or not reply_text.strip():
                    reply_text = "Encountered a minor response generation interruption. Let's retry."

                # ── MEMORY: log exchange and scan for preferences ────────────
                log_exchange(user_prompt, reply_text)
                await scan_exchange_for_preferences(user_prompt, reply_text)
                # ─────────────────────────────────────────────────────────────

                CONTEXT_HISTORY[channel_id].append({"role": "user", "content": user_prompt})
                CONTEXT_HISTORY[channel_id].append({"role": "assistant", "content": reply_text})

                if len(CONTEXT_HISTORY[channel_id]) > 10:
                    CONTEXT_HISTORY[channel_id] = CONTEXT_HISTORY[channel_id][-10:]

                await message.channel.send(reply_text)

    except Exception as e:
        print(f"Execution pipeline processing error: {e}")
        try:
            await message.channel.send("An unexpected error occurred. Resetting session context.")
        except Exception:
            pass
    finally:
        if TARGET_USER_ID and message.author.id == TARGET_USER_ID:
            last_activity_time = datetime.datetime.now()
            await asyncio.sleep(0.5)
            bot_is_processing = False


if __name__ == "__main__":
    if not DISCORD_BOT_TOKEN:
        print("CRITICAL RUNTIME ERROR: No 'DISCORD_BOT_TOKEN' key found inside your local .env configuration.")
    else:
        bot.run(DISCORD_BOT_TOKEN)