
import os
import re
import json
import asyncio
import logging
from datetime import datetime, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(level=logging.INFO)

TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
PORT = int(os.environ.get("PORT", "10000"))

MAPS = [
    "Ancient",
    "Anubis",
    "Cache",
    "Dust II",
    "Inferno",
    "Mirage",
    "Nuke",
]

MAP_IMAGES = {
    "Ancient": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_ancient_1_png.png",
    "Anubis": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_anubis_1_png.png",
    "Cache": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_cache_1_png.png",
    "Dust II": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_dust2_1_png.png",
    "Inferno": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_inferno_1_png.png",
    "Mirage": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_mirage_1_png.png",
    "Nuke": "https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/main/images/thumbs/de_nuke_1_png.png",
}

STATS_FILE = "stats.json"
HISTORY_FILE = "history.json"
TEAMS_FILE = "teams.json"

GAMES = {}
PENDING_VETO = {}

STATS = {}
HISTORY = []
TEAMS = []


# =========================
# СОХРАНЕНИЕ ДАННЫХ
# =========================

def load_json(filename, default):
    try:
        with open(filename, "r", encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(filename, data):
    with open(filename, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)


STATS = load_json(STATS_FILE, {})
HISTORY = load_json(HISTORY_FILE, [])
TEAMS = load_json(TEAMS_FILE, [])


def save_stats():
    save_json(STATS_FILE, STATS)


def save_history():
    save_json(HISTORY_FILE, HISTORY)


def save_teams():
    save_json(TEAMS_FILE, TEAMS)


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def team_name(game, side):
    return game["team_a"] if side == "A" else game["team_b"]


def opposite(side):
    return "B" if side == "A" else "A"


def get_team_stats(name):
    if name not in STATS:
        STATS[name] = {
            "matches": 0,
            "wins": 0,
            "losses": 0,
            "picks": {},
            "bans": {},
        }

    return STATS[name]


def get_winrate(data):
    matches = data.get("matches", 0)

    if not matches:
        return 0

    return round(data.get("wins", 0) / matches * 100, 1)


# =========================
# СОЗДАНИЕ МАТЧА
# =========================

def create_game(chat_id, team_a, team_b, match_format):
    sequences = {
        "bo1": [
            ("ban", "A"),
            ("ban", "B"),
            ("ban", "A"),
            ("ban", "B"),
            ("ban", "A"),
            ("ban", "B"),
        ],

        "bo3": [
            ("ban", "A"),
            ("ban", "B"),
            ("pick", "A"),
            ("pick", "B"),
            ("ban", "A"),
            ("ban", "B"),
        ],

        "bo5": [
            ("ban", "A"),
            ("ban", "B"),
            ("pick", "A"),
            ("pick", "B"),
            ("pick", "A"),
            ("pick", "B"),
        ],
    }

    GAMES[chat_id] = {
        "team_a": team_a,
        "team_b": team_b,
        "format": match_format,
        "turns": sequences[match_format],
        "turn_index": 0,
        "remaining": MAPS.copy(),
        "banned": [],
        "picks": [],
        "sides": {},
        "captains": {
            "A": None,
            "B": None,
        },
        "awaiting_side": None,
        "finished": False,
    }


# =========================
# КЛАВИАТУРЫ
# =========================

def team_keyboard(available, side):
    buttons = []
    row = []

    for team in available:
        index = TEAMS.index(team)

        row.append(
            InlineKeyboardButton(
                team,
                callback_data=f"team:{side}:{index}"
            )
        )

        if len(row) == 2:
            buttons.append(row)
            row = []

    if row:
        buttons.append(row)

    return InlineKeyboardMarkup(buttons)


def map_keyboard(available):
    buttons = []
    row = []

    for map_name in available:
        row.append(
            InlineKeyboardButton(
                map_name,
                callback_data=f"map:{map_name}"
            )
        )

        if len(row) == 2:
            buttons.append(row)
            row = []

    if row:
        buttons.append(row)

    return InlineKeyboardMarkup(buttons)


# =========================
# ВЫБОР КОМАНД
# =========================

async def ask_team(chat_id, context, side):
    pending = PENDING_VETO.get(chat_id)

    if not pending:
        return

    available = TEAMS.copy()

    if side == "B" and pending["team_a"]:
        available = [
            name for name in available
            if name.lower() != pending["team_a"].lower()
        ]

    if not available:
        await context.bot.send_message(
            chat_id,
            "Нет доступных команд."
        )
        PENDING_VETO.pop(chat_id, None)
        return

    label = "первую" if side == "A" else "вторую"

    await context.bot.send_message(
        chat_id,
        f"Выбери {label} команду:",
        reply_markup=team_keyboard(available, side)
    )


# =========================
# СОЗДАНИЕ ВЕТО
# =========================

async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Создавай вето в групповом чате."
        )
        return

    if chat.id in GAMES or chat.id in PENDING_VETO:
        await update.message.reply_text(
            "В этом чате уже есть активное вето или создание матча."
        )
        return

    args = " ".join(context.args).strip()

    match_format = None
    team_a = None
    team_b = None

    parts = args.split(maxsplit=1)

    if parts and parts[0].lower() in ("bo1", "bo3", "bo5"):
        match_format = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

    if args:
        sides = re.split(
            r"\s+vs\s+",
            args,
            flags=re.IGNORECASE
        )

        if len(sides) != 2 or not all(s.strip() for s in sides):
            await update.message.reply_text(
                "Примеры:\n"
                "/v\n"
                "/v 1 vs 2\n"
                "/v bo1 1 vs 2\n"
                "/v bo3 GOAT vs TEAM 2"
            )
            return

        team_a = sides[0].strip()
        team_b = sides[1].strip()

        if team_a.lower() == team_b.lower():
            await update.message.reply_text(
                "Нужно указать две разные команды."
            )
            return

    elif not TEAMS:
        await update.message.reply_text(
            "Список команд пуст. Сначала используй /registerteam."
        )
        return

    PENDING_VETO[chat.id] = {
        "format": match_format,
        "team_a": team_a,
        "team_b": team_b,
    }

    if match_format is None:
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("BO1", callback_data="format:bo1"),
            InlineKeyboardButton("BO3", callback_data="format:bo3"),
            InlineKeyboardButton("BO5", callback_data="format:bo5"),
        ]])

        await update.message.reply_text(
            "Выбери формат матча:",
            reply_markup=keyboard
        )
        return

    if team_a and team_b:
        PENDING_VETO.pop(chat.id, None)

        create_game(
            chat.id,
            team_a,
            team_b,
            match_format
        )

        await update.message.reply_text(
            f"✅ Матч создан!\n\n"
            f"⚔️ {team_a} vs {team_b}\n"
            f"Формат: {match_format.upper()}\n\n"
            "Капитаны должны назначить себя через /c A и /c B."
        )

        await show_turn(chat.id, context)
        return

    await ask_team(chat.id, context, "A")


# =========================
# РЕГИСТРАЦИЯ КОМАНД
# =========================

async def registerteam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Использование: /registerteam Название"
        )
        return

    name = " ".join(context.args).strip()

    if len(name) > 40:
        await update.message.reply_text(
            "Максимальная длина названия — 40 символов."
        )
        return

    if any(t.lower() == name.lower() for t in TEAMS):
        await update.message.reply_text(
            "Такая команда уже зарегистрирована."
        )
        return

    TEAMS.append(name)
    save_teams()

    await update.message.reply_text(
        f"✅ Команда {name} зарегистрирована!"
    )


async def teams(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not TEAMS:
        await update.message.reply_text(
            "Пока нет зарегистрированных команд."
        )
        return

    lines = ["📋 ЗАРЕГИСТРИРОВАННЫЕ КОМАНДЫ\n"]

    for i, name in enumerate(TEAMS, 1):
        lines.append(f"{i}. {name}")

    await update.message.reply_text("\n".join(lines))


# =========================
# КАПИТАНЫ
# =========================

async def captain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    game = GAMES.get(chat_id)

    if not game:
        await update.message.reply_text(
            "Сначала создай вето."
        )
        return

    if game["finished"]:
        await update.message.reply_text(
            "Вето уже завершено."
        )
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text(
            "Использование: /c A или /c B"
        )
        return

    side = context.args[0].upper()

    if game["captains"][opposite(side)] == user.id:
        await update.message.reply_text(
            "Ты уже капитан другой команды."
        )
        return

    if game["captains"][side] is not None:
        if game["captains"][side] != user.id:
            await update.message.reply_text(
                "У этой команды уже есть капитан."
            )
            return

    game["captains"][side] = user.id

    user_name = (
        user.first_name
        or user.username
        or str(user.id)
    )

    await update.message.reply_text(
        f"👤 {user_name} назначен капитаном "
        f"{team_name(game, side)}."
    )

    if game["turn_index"] < len(game["turns"]):
        current_side = game["turns"][game["turn_index"]][1]

        if current_side == side and not game["awaiting_side"]:
            await show_turn(chat_id, context)


# =========================
# ОТМЕНА ВЕТО
# =========================

async def cancel_veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    removed = False

    if chat_id in GAMES:
        del GAMES[chat_id]
        removed = True

    if chat_id in PENDING_VETO:
        del PENDING_VETO[chat_id]
        removed = True

    if removed:
        await update.message.reply_text("❌ Вето отменено.")
    else:
        await update.message.reply_text("Нет активного вето.")


# =========================
# ХОД ВЕТО
# =========================

async def show_turn(chat_id, context):
    game = GAMES.get(chat_id)

    if not game or game["finished"]:
        return

    if game["awaiting_side"]:
        return

    if game["turn_index"] >= len(game["turns"]):
        game["finished"] = True

        await context.bot.send_message(
            chat_id,
            "🏁 ВЕТО ЗАВЕРШЕНО!\n\n"
            f"⚔️ {game['team_a']} vs {game['team_b']}\n"
            f"Формат: {game['format'].upper()}\n"
            "Результаты карт ниже:"
        )

        for index, pick in enumerate(game["picks"], 1):
            map_name = pick["map"]
            side_info = game["sides"].get(map_name)

            if side_info:
                side_text = (
                    f"{side_info['team']} выбирает {side_info['side']}"
                )
            else:
                side_text = "Сторона не указана"

            caption = (
                f"🗺 {index}. {map_name.upper()}\n\n"
                f"🎯 PICK: {pick['team']}\n"
                f"⚔️ {side_text}"
            )

            await context.bot.send_photo(
                chat_id=chat_id,
                photo=MAP_IMAGES[map_name],
                caption=caption
            )

        decider = (
            game["remaining"][0]
            if game["remaining"]
            else "—"
        )

        if decider in MAP_IMAGES:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=MAP_IMAGES[decider],
                caption=(
                    f"🏆 DECIDER: {decider.upper()}\n\n"
                    "🔪 Сторона определяется ножевым раундом."
                )
            )
        else:
            await context.bot.send_message(
                chat_id,
                f"🏆 DECIDER: {decider}"
            )

        await context.bot.send_message(
            chat_id,
            "Чтобы записать результат матча:\n"
            "/r A — победила команда A\n"
            "/r B — победила команда B"
        )
        return

    action, side = game["turns"][game["turn_index"]]

    team = team_name(game, side)
    captain_id = game["captains"][side]

    action_text = "банит" if action == "ban" else "выбирает карту"

    if captain_id is None:
        await context.bot.send_message(
            chat_id,
            f"⏳ Ход команды {team}.\n"
            f"Капитан должен назначиться командой /c {side}."
        )
        return

    await context.bot.send_message(
        chat_id,
        f"🎮 {game['format'].upper()}\n\n"
        f"Команда {team} {action_text}.\n"
        "Выбрать карту может только её капитан:",
        reply_markup=map_keyboard(game["remaining"])
    )


# =========================
# РЕЗУЛЬТАТ МАТЧА
# =========================

async def result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    game = GAMES.get(chat_id)

    if not game or not game["finished"]:
        await update.message.reply_text(
            "Сначала нужно завершить вето."
        )
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text(
            "Использование: /r A или /r B"
        )
        return

    if user.id not in game["captains"].values():
        await update.message.reply_text(
            "Результат может записать только капитан одной из команд."
        )
        return

    winner_side = context.args[0].upper()
    loser_side = opposite(winner_side)

    winner = team_name(game, winner_side)
    loser = team_name(game, loser_side)

    winner_stats = get_team_stats(winner)
    loser_stats = get_team_stats(loser)

    winner_stats["matches"] += 1
    winner_stats["wins"] += 1

    loser_stats["matches"] += 1
    loser_stats["losses"] += 1

    for pick in game["picks"]:
        stats = get_team_stats(pick["team"])
        stats["picks"][pick["map"]] = (
            stats["picks"].get(pick["map"], 0) + 1
        )

    for ban in game["banned"]:
        stats = get_team_stats(ban["team"])
        stats["bans"][ban["map"]] = (
            stats["bans"].get(ban["map"], 0) + 1
        )

    save_stats()

    HISTORY.append({
        "team_a": game["team_a"],
        "team_b": game["team_b"],
        "winner": winner,
        "format": game["format"],
        "picks": game["picks"],
        "banned": game["banned"],
        "date": datetime.now(timezone.utc).strftime(
            "%d.%m.%Y %H:%M UTC"
        ),
    })

    save_history()

    await update.message.reply_text(
        "🏆 РЕЗУЛЬТАТ ЗАПИСАН!\n\n"
        f"🥇 Победитель: {winner}\n"
        f"🥈 Проигравший: {loser}\n\n"
        "Статистика обновлена."
    )

    del GAMES[chat_id]


# =========================
# ОБЩАЯ СТАТИСТИКА
# =========================

async def stat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text(
            "Статистика пока пустая."
        )
        return

    lines = ["📊 ОБЩАЯ СТАТИСТИКА\n"]

    for name, data in sorted(
        STATS.items(),
        key=lambda item: item[1].get("wins", 0),
        reverse=True
    ):
        lines.append(
            f"⚔️ {name}\n"
            f"Матчи: {data.get('matches', 0)} | "
            f"Победы: {data.get('wins', 0)} | "
            f"Поражения: {data.get('losses', 0)} | "
            f"Винрейт: {get_winrate(data)}%\n"
        )

    await update.message.reply_text("\n".join(lines))


# =========================
# ТОП КОМАНД
# =========================

async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text(
            "Статистика пока пустая."
        )
        return

    ranking = sorted(
        STATS.items(),
        key=lambda item: (
            item[1].get("wins", 0),
            get_winrate(item[1]),
            item[1].get("matches", 0),
        ),
        reverse=True
    )[:10]

    lines = ["🏆 ТОП-10 КОМАНД\n"]

    for i, (name, data) in enumerate(ranking, 1):
        lines.append(
            f"{i}. {name} — "
            f"{data.get('wins', 0)} побед, "
            f"{get_winrate(data)}% WR"
        )

    await update.message.reply_text("\n".join(lines))


# =========================
# ПРОФИЛЬ КОМАНДЫ
# =========================

async def team(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Использование: /team Название"
        )
        return

    name = " ".join(context.args).strip()

    actual_name = next(
        (t for t in STATS if t.lower() == name.lower()),
        None
    )

    if actual_name is None:
        actual_name = next(
            (t for t in TEAMS if t.lower() == name.lower()),
            None
        )

    if actual_name is None:
        await update.message.reply_text("Команда не найдена.")
        return

    data = get_team_stats(actual_name)

    lines = [
        f"👥 КОМАНДА {actual_name}\n",
        f"Матчи: {data['matches']}",
        f"Победы: {data['wins']}",
        f"Поражения: {data['losses']}",
        f"Винрейт: {get_winrate(data)}%",
        "\n🗺 Пики:",
    ]

    if data["picks"]:
        for map_name, count in data["picks"].items():
            lines.append(f"{map_name}: {count}")
    else:
        lines.append("Пиков пока нет.")

    lines.append("\n🚫 Баны:")

    if data["bans"]:
        for map_name, count in data["bans"].items():
            lines.append(f"{map_name}: {count}")
    else:
        lines.append("Банов пока нет.")

    lines.append("\n📋 Последние матчи:")

    recent = [
        match for match in reversed(HISTORY)
        if actual_name in (match["team_a"], match["team_b"])
    ][:5]

    if recent:
        for match in recent:
            status = "🏆" if match["winner"] == actual_name else "❌"

            opponent = (
                match["team_b"]
                if match["team_a"] == actual_name
                else match["team_a"]
            )

            lines.append(
                f"{status} vs {opponent} — {match['date']}"
            )
    else:
        lines.append("Матчей пока нет.")

    await update.message.reply_text("\n".join(lines))


# =========================
# ИСТОРИЯ МАТЧЕЙ
# =========================

async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    amount = 10

    if context.args:
        try:
            amount = max(1, min(int(context.args[0]), 30))
        except ValueError:
            await update.message.reply_text(
                "Использование: /history или /history 20"
            )
            return

    if not HISTORY:
        await update.message.reply_text("История матчей пуста.")
        return

    lines = [f"📜 ПОСЛЕДНИЕ {amount} МАТЧЕЙ\n"]

    for match in reversed(HISTORY[-amount:]):
        lines.append(
            f"⚔️ {match['team_a']} vs {match['team_b']}\n"
            f"🏆 Победитель: {match['winner']}\n"
            f"Формат: {match['format'].upper()}\n"
            f"📅 {match['date']}\n"
        )

    await update.message.reply_text("\n".join(lines))


# =========================
# ПРОВЕРКА АДМИНИСТРАТОРА
# =========================

async def check_admin(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if chat.type not in ("group", "supergroup"):
        return False

    member = await context.bot.get_chat_member(chat.id, user.id)

    return member.status in ("administrator", "creator")


# =========================
# СБРОС СТАТИСТИКИ
# =========================

async def resetstat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_admin(update, context):
        await update.message.reply_text(
            "Сбрасывать статистику могут только администраторы."
        )
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Да, сбросить", callback_data="reset:yes"),
        InlineKeyboardButton("Отмена", callback_data="reset:no"),
    ]])

    await update.message.reply_text(
        "⚠️ Сбросить всю статистику и историю матчей?",
        reply_markup=keyboard
    )


# =========================
# ПОМОЩЬ
# =========================

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 КОМАНДЫ БОТА\n\n"

        "🎮 ВЕТО\n"
        "/v — создать вето кнопками\n"
        "/v 1 vs 2 — выбрать формат и создать матч\n"
        "/v bo1 1 vs 2 — создать BO1\n"
        "/v bo3 1 vs 2 — создать BO3\n"
        "/v bo5 1 vs 2 — создать BO5\n"
        "/c A — стать капитаном A\n"
        "/c B — стать капитаном B\n"
        "/cancelveto — отменить вето\n\n"

        "🏆 РЕЗУЛЬТАТЫ\n"
        "/r A или /r B — записать победителя\n\n"

        "👥 КОМАНДЫ\n"
        "/registerteam Название — регистрация\n"
        "/teams — список команд\n"
        "/team Название — профиль\n\n"

        "📊 СТАТИСТИКА\n"
        "/stat — общая статистика\n"
        "/top — топ-10 команд\n"
        "/history — последние 10 матчей\n"
        "/history 20 — последние 20 матчей\n"
        "/resetstat — сброс статистики (администратор)"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await help_command(update, context)


# =========================
# ОБРАБОТКА КНОПОК
# =========================

async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    chat_id = query.message.chat_id
    data = query.data

    # ---------------------
    # ВЫБОР ФОРМАТА
    # ---------------------

    if data.startswith("format:"):
        pending = PENDING_VETO.get(chat_id)

        if not pending:
            await query.answer("Создание матча уже завершено.")
            return

        match_format = data.split(":", 1)[1]

        if match_format not in ("bo1", "bo3", "bo5"):
            await query.answer("Неверный формат.")
            return

        pending["format"] = match_format

        team_a = pending.get("team_a")
        team_b = pending.get("team_b")

        if team_a and team_b:
            PENDING_VETO.pop(chat_id, None)

            create_game(chat_id, team_a, team_b, match_format)

            await query.answer()
            await query.edit_message_text(
                f"✅ Матч создан!\n\n"
                f"{team_a} vs {team_b}\n"
                f"Формат: {match_format.upper()}\n\n"
                "Капитаны должны назначить себя через /c A и /c B."
            )

            await show_turn(chat_id, context)
        else:
            await query.answer()
            await query.edit_message_text(
                f"Формат выбран: {match_format.upper()}"
            )

            await ask_team(chat_id, context, "A")

        return

    # ---------------------
    # ВЫБОР КОМАНДЫ
    # ---------------------

    if data.startswith("team:"):
        pending = PENDING_VETO.get(chat_id)

        if not pending:
            await query.answer("Создание матча уже завершено.")
            return

        parts = data.split(":")

        if len(parts) != 3:
            await query.answer()
            return

        side = parts[1]

        try:
            index = int(parts[2])
            selected = TEAMS[index]
        except (ValueError, IndexError):
            await query.answer("Команда не найдена.")
            return

        if side == "A":
            pending["team_a"] = selected

            await query.answer()
            await query.edit_message_text(
                f"Первая команда: {selected}"
            )

            await ask_team(chat_id, context, "B")
            return

        if side == "B":
            if selected.lower() == pending["team_a"].lower():
                await query.answer(
                    "Выбери другую команду.",
                    show_alert=True
                )
                return

            team_a = pending["team_a"]
            team_b = selected
            match_format = pending["format"]

            if match_format not in ("bo1", "bo3", "bo5"):
                await query.answer(
                    "Сначала выбери формат матча.",
                    show_alert=True
                )
                return

            PENDING_VETO.pop(chat_id, None)

            create_game(chat_id, team_a, team_b, match_format)

            await query.answer()
            await query.edit_message_text(
                f"✅ Матч создан!\n\n"
                f"{team_a} vs {team_b}\n"
                f"Формат: {match_format.upper()}\n\n"
                "Капитаны должны назначить себя через /c A и /c B."
            )

            await show_turn(chat_id, context)
            return

        await query.answer()
        return

    # ---------------------
    # ВЫБОР КАРТЫ
    # ---------------------

    if data.startswith("map:"):
        game = GAMES.get(chat_id)

        if not game or game["finished"]:
            await query.answer("Это вето уже завершено.")
            return

        if game["awaiting_side"]:
            await query.answer(
                "Сначала нужно выбрать сторону.",
                show_alert=True
            )
            return

        if game["turn_index"] >= len(game["turns"]):
            await query.answer()
            return

        action, side = game["turns"][game["turn_index"]]

        if game["captains"][side] != query.from_user.id:
            await query.answer(
                "❌ Выбирать карту может только капитан своей команды.",
                show_alert=True
            )
            return

        map_name = data.split(":", 1)[1]

        if map_name not in game["remaining"]:
            await query.answer(
                "Эта карта уже выбрана или забанена.",
                show_alert=True
            )
            return

        await query.answer()

        current_team = team_name(game, side)
        game["remaining"].remove(map_name)

        # БАН
        if action == "ban":
            game["banned"].append({
                "map": map_name,
                "team": current_team,
            })

            game["turn_index"] += 1

            await query.edit_message_text(
                f"🚫 {current_team} забанила {map_name}"
            )

            await show_turn(chat_id, context)
            return

        # ПИК
        game["picks"].append({
            "map": map_name,
            "team": current_team,
        })

        game["awaiting_side"] = opposite(side)

        choosing_team = team_name(
            game,
            game["awaiting_side"]
        )

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("CT", callback_data="side:CT"),
            InlineKeyboardButton("T", callback_data="side:T"),
        ]])

        await query.edit_message_text(
            f"🗺 {current_team} выбрала {map_name}."
        )

        await context.bot.send_message(
            chat_id,
            f"Какую сторону выбирает {choosing_team} "
            f"на карте {map_name}?",
            reply_markup=keyboard
        )

        return

    # ---------------------
    # ВЫБОР СТОРОНЫ
    # ---------------------

    if data.startswith("side:"):
        game = GAMES.get(chat_id)

        if not game or game["finished"] or not game["awaiting_side"]:
            await query.answer("Сейчас выбор стороны недоступен.")
            return

        side = game["awaiting_side"]

        if game["captains"][side] != query.from_user.id:
            await query.answer(
                "❌ Сторону может выбирать только капитан этой команды.",
                show_alert=True
            )
            return

        chosen_side = data.split(":", 1)[1]

        if chosen_side not in ("CT", "T"):
            await query.answer()
            return

        await query.answer()

        pick = game["picks"][-1]
        map_name = pick["map"]

        game["sides"][map_name] = {
            "team": team_name(game, side),
            "side": chosen_side,
        }

        game["awaiting_side"] = None
        game["turn_index"] += 1

        await query.edit_message_text(
            f"✅ {team_name(game, side)} выбрала сторону "
            f"{chosen_side} на карте {map_name}."
        )

        await show_turn(chat_id, context)
        return

    # ---------------------
    # СБРОС СТАТИСТИКИ
    # ---------------------

    if data == "reset:yes":
        if not await check_admin(update, context):
            await query.answer(
                "Только администратор может сбросить статистику.",
                show_alert=True
            )
            return

        STATS.clear()
        HISTORY.clear()

        save_stats()
        save_history()

        await query.answer()
        await query.edit_message_text(
            "✅ Статистика и история матчей сброшены."
        )
        return

    if data == "reset:no":
        await query.answer()
        await query.edit_message_text("Сброс отменён.")
        return

    await query.answer()


# =========================
# ЗАПУСК БОТА
# =========================

def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))

    app.add_handler(CommandHandler("v", veto))
    app.add_handler(CommandHandler("veto", veto))

    app.add_handler(CommandHandler("captain", captain))
    app.add_handler(CommandHandler("c", captain))

    app.add_handler(CommandHandler("cancelveto", cancel_veto))

    app.add_handler(CommandHandler("result", result))
    app.add_handler(CommandHandler("r", result))

    app.add_handler(CommandHandler("stat", stat))
    app.add_handler(CommandHandler("top", top))
    app.add_handler(CommandHandler("team", team))
    app.add_handler(CommandHandler("history", history))
    app.add_handler(CommandHandler("resetstat", resetstat))

    app.add_handler(CommandHandler("registerteam", registerteam))
    app.add_handler(CommandHandler("teams", teams))

    app.add_handler(CallbackQueryHandler(button_handler))

    async def run():
        await app.initialize()
        await app.start()

        await app.updater.start_webhook(
            listen="0.0.0.0",
            port=PORT,
            url_path="telegram",
            webhook_url=f"{BASE_URL}/telegram",
        )

        logging.info("Bot started")

        await asyncio.Event().wait()

    asyncio.run(run())


if __name__ == "__main__":
    main()
