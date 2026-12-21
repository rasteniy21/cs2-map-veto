
import os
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

GAMES = {}

STATS_FILE = "stats.json"
HISTORY_FILE = "history.json"

# -------------------------
# ЗАГРУЗКА И СОХРАНЕНИЕ
# -------------------------

def load_json(filename, default):
    if os.path.exists(filename):
        try:
            with open(filename, "r", encoding="utf-8") as file:
                return json.load(file)
        except (json.JSONDecodeError, OSError):
            logging.exception("Не удалось загрузить %s", filename)

    return default


def save_json(filename, data):
    with open(filename, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)


STATS = load_json(STATS_FILE, {})
HISTORY = load_json(HISTORY_FILE, [])


def save_stats():
    save_json(STATS_FILE, STATS)


def save_history():
    save_json(HISTORY_FILE, HISTORY)


# -------------------------
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# -------------------------

def team_name(game, team):
    return game["teams"][team]


def opposite(team):
    return "B" if team == "A" else "A"


def get_winrate(data):
    matches = data.get("matches", 0)

    if matches == 0:
        return 0

    return data.get("wins", 0) / matches * 100


def create_game(team_a, team_b, match_format):
    turns = {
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

    return {
        "format": match_format.upper(),
        "turns": turns[match_format],
        "teams": {
            "A": team_a,
            "B": team_b,
        },
        "captains": {
            "A": None,
            "B": None,
        },
        "remaining": MAPS.copy(),
        "bans": [],
        "ban_records": [],
        "picks": [],
        "sides": {},
        "turn_index": 0,
        "phase": "waiting",
        "current_team": None,
        "pending_map": None,
    }


# -------------------------
# HELP И START
# -------------------------

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    await update.message.reply_text(
        "🎮 CS2 MAP VETO BOT — HELP\n\n"

        "⚔️ СОЗДАНИЕ ВЕТО\n"
        "/v GOAT vs TEAM 2 — создать вето\n"
        "/v bo1 GOAT vs TEAM 2 — создать BO1\n"
        "/v bo3 GOAT vs TEAM 2 — создать BO3\n"
        "/v bo5 GOAT vs TEAM 2 — создать BO5\n"
        "/veto — альтернативная команда для /v\n\n"

        "👥 КАПИТАНЫ\n"
        "/captain A — капитан команды A\n"
        "/captain B — капитан команды B\n"
        "/c A или /c B — короткая команда\n\n"

        "🏆 РЕЗУЛЬТАТЫ\n"
        "/r A — победила команда A\n"
        "/r B — победила команда B\n"
        "/result A или /result B — альтернативная команда\n\n"

        "📊 СТАТИСТИКА\n"
        "/stat — общая статистика\n"
        "/top — топ-10 команд\n"
        "/team GOAT — профиль команды\n"
        "/history — последние 10 матчей\n"
        "/history 20 — последние 20 матчей\n\n"

        "⚙️ УПРАВЛЕНИЕ\n"
        "/cancelveto — отменить активное вето\n"
        "/resetstat — сбросить статистику и историю (для админов)\n"
        "/help — список всех команд\n"
        "/start — приветствие"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await help_command(update, context)


# -------------------------
# ОБЩАЯ СТАТИСТИКА
# -------------------------

async def stat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text(
            "📊 Статистика пока пустая."
        )
        return

    lines = ["📊 СТАТИСТИКА КОМАНД\n"]

    for name, data in sorted(
        STATS.items(),
        key=lambda item: item[1].get("wins", 0),
        reverse=True,
    ):
        matches = data.get("matches", 0)
        wins = data.get("wins", 0)
        losses = data.get("losses", 0)
        winrate = get_winrate(data)

        lines.append(
            f"🏆 {name}\n"
            f"Матчей: {matches}\n"
            f"Побед: {wins}\n"
            f"Поражений: {losses}\n"
            f"Винрейт: {winrate:.1f}%\n"
        )

    await update.message.reply_text("\n".join(lines))


# -------------------------
# ТОП КОМАНД
# -------------------------

async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text(
            "🏆 Пока нет команд в рейтинге."
        )
        return

    teams = sorted(
        STATS.items(),
        key=lambda item: (
            item[1].get("wins", 0),
            get_winrate(item[1]),
            item[1].get("matches", 0),
        ),
        reverse=True,
    )

    lines = ["🏆 РЕЙТИНГ КОМАНД\n"]

    for index, (name, data) in enumerate(teams[:10], start=1):
        wins = data.get("wins", 0)
        matches = data.get("matches", 0)
        winrate = get_winrate(data)

        lines.append(
            f"{index}. {name}\n"
            f"   Побед: {wins} | Матчей: {matches}\n"
            f"   Винрейт: {winrate:.1f}%\n"
        )

    await update.message.reply_text("\n".join(lines))


# -------------------------
# ПРОФИЛЬ КОМАНДЫ
# -------------------------

async def team(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Используй: /team GOAT"
        )
        return

    requested_name = " ".join(context.args).strip()

    actual_name = next(
        (
            name for name in STATS
            if name.lower() == requested_name.lower()
        ),
        None,
    )

    if actual_name is None:
        await update.message.reply_text(
            f"Команда {requested_name} пока не найдена."
        )
        return

    data = STATS[actual_name]

    matches = data.get("matches", 0)
    wins = data.get("wins", 0)
    losses = data.get("losses", 0)
    winrate = get_winrate(data)

    lines = [
        f"🏆 ПРОФИЛЬ {actual_name.upper()}",
        "",
        f"Матчей: {matches}",
        f"Побед: {wins}",
        f"Поражений: {losses}",
        f"Винрейт: {winrate:.1f}%",
        "",
        "🗺 ПИКИ КАРТ:",
    ]

    picks = data.get("picks", {})
    bans = data.get("bans", {})

    if picks:
        for map_name, count in sorted(
            picks.items(),
            key=lambda item: item[1],
            reverse=True,
        ):
            lines.append(f"• {map_name}: {count}")
    else:
        lines.append("Пиков пока нет.")

    lines.append("")
    lines.append("🚫 БАНЫ КАРТ:")

    if bans:
        for map_name, count in sorted(
            bans.items(),
            key=lambda item: item[1],
            reverse=True,
        ):
            lines.append(f"• {map_name}: {count}")
    else:
        lines.append("Банов пока нет.")

    recent = [
        match for match in reversed(HISTORY)
        if (
            match.get("team_a", "").lower() == actual_name.lower()
            or match.get("team_b", "").lower() == actual_name.lower()
        )
    ][:5]

    lines.append("")
    lines.append("📜 ПОСЛЕДНИЕ МАТЧИ:")

    if recent:
        for match in recent:
            opponent = (
                match["team_b"]
                if match["team_a"].lower() == actual_name.lower()
                else match["team_a"]
            )

            won = match["winner"].lower() == actual_name.lower()
            result_text = "ПОБЕДА" if won else "ПОРАЖЕНИЕ"

            lines.append(
                f"• {result_text} против {opponent} ({match['format']})"
            )
    else:
        lines.append("Матчей пока нет.")

    await update.message.reply_text("\n".join(lines))


# -------------------------
# ИСТОРИЯ МАТЧЕЙ
# -------------------------

async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not HISTORY:
        await update.message.reply_text(
            "📜 История матчей пока пустая."
        )
        return

    limit = 10

    if context.args:
        try:
            limit = max(1, min(int(context.args[0]), 20))
        except ValueError:
            await update.message.reply_text(
                "Используй: /history или /history 20"
            )
            return

    matches = list(reversed(HISTORY[-limit:]))

    lines = ["📜 ПОСЛЕДНИЕ МАТЧИ\n"]

    for index, match in enumerate(matches, start=1):
        lines.append(
            f"{index}. {match['team_a']} VS {match['team_b']}\n"
            f"   Формат: {match['format']}\n"
            f"   Победитель: {match['winner']}\n"
            f"   Дата: {match['date']}\n"
        )

    await update.message.reply_text("\n".join(lines))


# -------------------------
# СБРОС СТАТИСТИКИ
# -------------------------

async def resetstat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Сбрасывать статистику можно только в группе."
        )
        return

    member = await context.bot.get_chat_member(chat.id, user.id)

    if member.status not in ("administrator", "creator"):
        await update.message.reply_text(
            "⛔ Только администратор группы может сбросить статистику."
        )
        return

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "Да, сбросить",
                callback_data="resetstat:yes",
            ),
            InlineKeyboardButton(
                "Отмена",
                callback_data="resetstat:no",
            ),
        ]
    ])

    await update.message.reply_text(
        "⚠️ Ты уверен, что хочешь сбросить статистику и историю матчей?",
        reply_markup=keyboard,
    )


# -------------------------
# ХОДЫ ВЕТО
# -------------------------

async def show_turn(chat_id, context, game):
    if (
        game["captains"]["A"] is None
        or game["captains"]["B"] is None
    ):
        await context.bot.send_message(
            chat_id,
            "Ожидаю регистрации обоих капитанов."
        )
        return

    turns = game["turns"]

    if game["turn_index"] >= len(turns):
        match_format = game["format"]

        await context.bot.send_message(
            chat_id,
            f"🏆 FINAL VETO {match_format}\n\n"
            f"{team_name(game, 'A')} VS {team_name(game, 'B')}"
        )

        for pick in game["picks"]:
            map_name = pick["map"]
            team_letter = pick["team"]
            side_info = game["sides"][map_name]

            side_team = side_info["team"]
            side = side_info["side"]

            caption = (
                f"🗺 {map_name.upper()}\n\n"
                f"{team_name(game, team_letter)} — PICK\n"
                f"{team_name(game, side_team)} — {side}"
            )

            await context.bot.send_photo(
                chat_id=chat_id,
                photo=MAP_IMAGES[map_name],
                caption=caption,
            )

        if game["remaining"]:
            decider = game["remaining"][0]

            await context.bot.send_photo(
                chat_id=chat_id,
                photo=MAP_IMAGES[decider],
                caption=(
                    f"🏆 DECIDER: {decider.upper()}\n\n"
                    f"🔪 KNIFE ROUND"
                ),
            )

        return

    action, team_letter = turns[game["turn_index"]]

    game["phase"] = action
    game["current_team"] = team_letter

    buttons = []

    for index, map_name in enumerate(MAPS):
        if map_name in game["remaining"]:
            buttons.append(
                InlineKeyboardButton(
                    map_name,
                    callback_data=f"{action}:{index}",
                )
            )

    keyboard = [
        buttons[index:index + 2]
        for index in range(0, len(buttons), 2)
    ]

    action_name = (
        "БАНИТ"
        if action == "ban"
        else "ВЫБИРАЕТ КАРТУ"
    )

    await context.bot.send_message(
        chat_id,
        f"🎮 {team_name(game, team_letter)} — {action_name}",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# -------------------------
# СОЗДАНИЕ ВЕТО
# -------------------------

async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Создавай вето в групповом чате."
        )
        return

    if chat.id in GAMES:
        await update.message.reply_text(
            "В этом чате уже есть активное вето. Используй /cancelveto."
        )
        return

    args = context.args

    if not args:
        await update.message.reply_text(
            "Пример: /v GOAT vs TEAM 2"
        )
        return

    formats = ("bo1", "bo3", "bo5")
    match_format = None

    if args[0].lower() in formats:
        match_format = args[0].lower()
        text = " ".join(args[1:])
    else:
        text = " ".join(args)

    parts = text.split(" vs ", 1)

    if len(parts) != 2 or not all(part.strip() for part in parts):
        await update.message.reply_text(
            "Формат:\n"
            "/v GOAT vs TEAM 2\n"
            "/v bo3 GOAT vs TEAM 2"
        )
        return

    team_a = parts[0].strip()
    team_b = parts[1].strip()

    if team_a.lower() == team_b.lower():
        await update.message.reply_text(
            "Названия команд должны отличаться."
        )
        return

    if match_format:
        GAMES[chat.id] = create_game(
            team_a,
            team_b,
            match_format,
        )

        await update.message.reply_text(
            f"⚔️ ВЕТО {match_format.upper()}\n\n"
            f"Команда A: {team_a}\n"
            f"Команда B: {team_b}\n\n"
            "Теперь капитаны должны зарегистрироваться:\n"
            "/captain A\n"
            "/captain B"
        )
        return

    context.chat_data["pending_veto"] = {
        "A": team_a,
        "B": team_b,
        "creator": update.effective_user.id,
    }

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("BO1", callback_data="format:bo1"),
            InlineKeyboardButton("BO3", callback_data="format:bo3"),
            InlineKeyboardButton("BO5", callback_data="format:bo5"),
        ]
    ])

    await update.message.reply_text(
        f"⚔️ {team_a} VS {team_b}\n\nВыбери формат матча:",
        reply_markup=keyboard,
    )


# -------------------------
# РЕГИСТРАЦИЯ КАПИТАНОВ
# -------------------------

async def captain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    if chat_id not in GAMES:
        await update.message.reply_text(
            "Сначала создай вето командой /v."
        )
        return

    if (
        not context.args
        or context.args[0].upper() not in ("A", "B")
    ):
        await update.message.reply_text(
            "Используй /captain A или /captain B."
        )
        return

    team_letter = context.args[0].upper()
    game = GAMES[chat_id]

    if game["captains"][team_letter] is not None:
        await update.message.reply_text(
            "Капитан этой команды уже зарегистрирован."
        )
        return

    if user_id in game["captains"].values():
        await update.message.reply_text(
            "Ты уже зарегистрирован капитаном другой команды."
        )
        return

    game["captains"][team_letter] = user_id

    await update.message.reply_text(
        f"✅ Ты зарегистрирован капитаном команды "
        f"{team_name(game, team_letter)}."
    )

    if all(game["captains"].values()):
        await show_turn(chat_id, context, game)


# -------------------------
# ОБРАБОТКА КНОПОК
# -------------------------

async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat_id
    user_id = query.from_user.id

    # Сброс статистики и истории
    if query.data.startswith("resetstat:"):
        if query.data == "resetstat:no":
            await query.edit_message_text(
                "Сброс отменён."
            )
            return

        member = await context.bot.get_chat_member(
            chat_id,
            user_id,
        )

        if member.status not in ("administrator", "creator"):
            await query.edit_message_text(
                "⛔ Только администратор может выполнить сброс."
            )
            return

        STATS.clear()
        HISTORY.clear()

        save_stats()
        save_history()

        await query.edit_message_text(
            "🗑 Статистика и история матчей сброшены!"
        )
        return

    # Выбор формата
    if query.data.startswith("format:"):
        pending = context.chat_data.get("pending_veto")

        if not pending:
            await query.edit_message_text(
                "Создание этого матча уже отменено."
            )
            return

        if user_id != pending["creator"]:
            await query.edit_message_text(
                "Выбрать формат может только создатель матча."
            )
            return

        if chat_id in GAMES:
            await query.edit_message_text(
                "В этом чате уже есть активное вето."
            )
            context.chat_data.pop("pending_veto", None)
            return

        match_format = query.data.split(":")[1]

        if match_format not in ("bo1", "bo3", "bo5"):
            return

        GAMES[chat_id] = create_game(
            pending["A"],
            pending["B"],
            match_format,
        )

        context.chat_data.pop("pending_veto", None)

        await query.edit_message_text(
            f"⚔️ ВЕТО {match_format.upper()}\n\n"
            f"Команда A: {pending['A']}\n"
            f"Команда B: {pending['B']}\n\n"
            "Теперь капитаны должны зарегистрироваться:\n"
            "/captain A\n"
            "/captain B"
        )
        return

    if chat_id not in GAMES:
        await query.edit_message_text(
            "Это вето уже неактивно."
        )
        return

    game = GAMES[chat_id]

    # Выбор стороны
    if game["phase"] == "side":
        team_letter = game["side_team"]

        if user_id != game["captains"][team_letter]:
            await query.edit_message_text(
                "Сейчас ход другого капитана."
            )
            return

        side = query.data.split(":")[1]

        if side not in ("CT", "T"):
            return

        map_name = game["pending_map"]

        game["sides"][map_name] = {
            "team": team_letter,
            "side": side,
        }

        game["turn_index"] += 1
        game["phase"] = "waiting"

        await query.edit_message_text(
            f"✅ {team_name(game, team_letter)} начинает за {side} "
            f"на карте {map_name}."
        )

        await show_turn(chat_id, context, game)
        return

    if game["phase"] not in ("ban", "pick"):
        await query.edit_message_text(
            "Сейчас ход недоступен."
        )
        return

    turns = game["turns"]
    action, team_letter = turns[game["turn_index"]]

    if user_id != game["captains"][team_letter]:
        await query.edit_message_text(
            "Сейчас ход капитана другой команды."
        )
        return

    try:
        map_index = int(query.data.split(":")[1])
        map_name = MAPS[map_index]
    except (ValueError, IndexError):
        return

    if map_name not in game["remaining"]:
        await query.edit_message_text(
            "Эта карта уже недоступна."
        )
        return

    game["remaining"].remove(map_name)

    # BAN
    if action == "ban":
        game["bans"].append(map_name)

        game["ban_records"].append({
            "team": team_letter,
            "map": map_name,
        })

        game["turn_index"] += 1

        await query.edit_message_text(
            f"🚫 {team_name(game, team_letter)} забанила {map_name}."
        )

        await show_turn(chat_id, context, game)
        return

    # PICK
    game["picks"].append({
        "team": team_letter,
        "map": map_name,
    })

    game["pending_map"] = map_name
    game["side_team"] = opposite(team_letter)
    game["phase"] = "side"

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("CT", callback_data="side:CT"),
            InlineKeyboardButton("T", callback_data="side:T"),
        ]
    ])

    await query.edit_message_text(
        f"🗺 {team_name(game, team_letter)} выбрала {map_name}!\n\n"
        f"Теперь {team_name(game, opposite(team_letter))} выбирает сторону:",
        reply_markup=keyboard,
    )


# -------------------------
# ОТМЕНА ВЕТО
# -------------------------

async def cancel_veto(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    chat_id = update.effective_chat.id

    if chat_id in GAMES:
        del GAMES[chat_id]

        await update.message.reply_text(
            "Вето отменено."
        )
    else:
        await update.message.reply_text(
            "Активного вето нет."
        )


# -------------------------
# ЗАПИСЬ РЕЗУЛЬТАТА
# -------------------------

async def result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    if chat_id not in GAMES:
        await update.message.reply_text(
            "Нет активного матча."
        )
        return

    game = GAMES[chat_id]

    if game["turn_index"] < len(game["turns"]):
        await update.message.reply_text(
            "Сначала завершите вето."
        )
        return

    if (
        len(context.args) != 1
        or context.args[0].upper() not in ("A", "B")
    ):
        await update.message.reply_text(
            "Используй: /r A или /r B"
        )
        return

    winner = context.args[0].upper()

    if user_id not in game["captains"].values():
        await update.message.reply_text(
            "Результат может записать только капитан."
        )
        return

    if game.get("result_saved"):
        await update.message.reply_text(
            "Результат этого матча уже записан."
        )
        return

    loser = opposite(winner)

    # Подготовка статистики команд
    for team_letter in ("A", "B"):
        name = team_name(game, team_letter)

        data = STATS.setdefault(name, {
            "matches": 0,
            "wins": 0,
            "losses": 0,
            "picks": {},
            "bans": {},
        })

        data.setdefault("matches", 0)
        data.setdefault("wins", 0)
        data.setdefault("losses", 0)
        data.setdefault("picks", {})
        data.setdefault("bans", {})

    winner_name = team_name(game, winner)
    loser_name = team_name(game, loser)

    STATS[winner_name]["matches"] += 1
    STATS[winner_name]["wins"] += 1

    STATS[loser_name]["matches"] += 1
    STATS[loser_name]["losses"] += 1

    # Сохраняем пики
    for pick in game["picks"]:
        name = team_name(game, pick["team"])
        map_name = pick["map"]

        STATS[name]["picks"][map_name] = (
            STATS[name]["picks"].get(map_name, 0) + 1
        )

    # Сохраняем баны
    for ban in game.get("ban_records", []):
        name = team_name(game, ban["team"])
        map_name = ban["map"]

        STATS[name]["bans"][map_name] = (
            STATS[name]["bans"].get(map_name, 0) + 1
        )

    # Записываем матч в историю
    match_record = {
        "date": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "format": game["format"],
        "team_a": team_name(game, "A"),
        "team_b": team_name(game, "B"),
        "winner": winner_name,
        "loser": loser_name,
        "picks": game["picks"],
        "bans": game["ban_records"],
    }

    HISTORY.append(match_record)

    save_stats()
    save_history()

    game["result_saved"] = True

    await update.message.reply_text(
        f"🏆 ПОБЕДИТЕЛЬ: {winner_name}!\n\n"
        f"📊 Статистика обновлена.\n"
        f"📜 Матч добавлен в историю."
    )


# -------------------------
# ЗАПУСК БОТА
# -------------------------

async def main():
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

    app.add_handler(CallbackQueryHandler(button_handler))

    await app.initialize()
    await app.start()

    await app.updater.start_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path="telegram",
        webhook_url=f"{BASE_URL}/telegram",
    )

    print("BOT STARTED")

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
