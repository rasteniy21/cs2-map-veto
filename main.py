import os
import json
import asyncio
import random
import logging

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

TURNS = [
    ("ban", "A"),
    ("ban", "B"),
    ("pick", "A"),
    ("pick", "B"),
    ("ban", "A"),
    ("ban", "B"),
]

GAMES = {}
STATS_FILE = "stats.json"


def load_stats():
    if os.path.exists(STATS_FILE):
        try:
            with open(STATS_FILE, "r", encoding="utf-8") as file:
                return json.load(file)
        except (json.JSONDecodeError, OSError):
            return {}

    return {}


async def stat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text("Статистика пока пустая.")
        return

    lines = ["📊 СТАТИСТИКА КОМАНД\n"]

    for name, data in STATS.items():
        matches = data["matches"]
        wins = data["wins"]
        losses = data["losses"]
        winrate = wins / matches * 100 if matches else 0

        lines.append(
            f"🏆 {name}\n"
            f"Матчей: {matches}\n"
            f"Побед: {wins}\n"
            f"Поражений: {losses}\n"
            f"Винрейт: {winrate:.1f}%\n"
        )

        if data["picks"]:
            lines.append("🗺 Частые пики:")
            for map_name, count in sorted(
                data["picks"].items(),
                key=lambda item: item[1],
                reverse=True,
            ):
                lines.append(f"  {map_name}: {count}")

        if data["bans"]:
            lines.append("🚫 Частые баны:")
            for map_name, count in sorted(
                data["bans"].items(),
                key=lambda item: item[1],
                reverse=True,
            ):
                lines.append(f"  {map_name}: {count}")

        lines.append("")

    await update.message.reply_text("\n".join(lines))


def team_name(game, team):
    return game["teams"][team]


def opposite(team):
    return "B" if team == "A" else "A"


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
        "teams": {"A": team_a, "B": team_b},
        "captains": {"A": None, "B": None},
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
    
async def show_turn(chat_id, context, game):
    if game["captains"]["A"] is None or game["captains"]["B"] is None:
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
            team = pick["team"]
            side_info = game["sides"][map_name]

            side_team = side_info["team"]
            side = side_info["side"]

            caption = (
                f"🗺 {map_name.upper()}\n\n"
                f"{team_name(game, team)} — PICK\n"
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

    action, team = turns[game["turn_index"]]
    game["phase"] = action
    game["current_team"] = team

    buttons = []

    for i, map_name in enumerate(MAPS):
        if map_name in game["remaining"]:
            buttons.append(
                InlineKeyboardButton(
                    map_name,
                    callback_data=f"{action}:{i}",
                )
            )

    keyboard = [
        buttons[i:i + 2]
        for i in range(0, len(buttons), 2)
    ]

    action_name = (
        "БАНИТ"
        if action == "ban"
        else "ВЫБИРАЕТ КАРТУ"
    )

    await context.bot.send_message(
        chat_id,
        f"🎮 {team_name(game, team)} — {action_name}",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Создавай вето в групповом чате."
        )
        return

    if len(context.args) < 3:
        await update.message.reply_text(
            "Формат команды:\n"
            "/v bo1 Team A vs Team B\n"
            "/v bo3 Team A vs Team B\n"
            "/v bo5 Team A vs Team B"
        )
        return

    match_format = context.args[0].lower()
    text = " ".join(context.args[1:])
    parts = text.split(" vs ", 1)

    if match_format not in ("bo1", "bo3", "bo5"):
        await update.message.reply_text(
            "Выбери формат: BO1, BO3 или BO5."
        )
        return

    if len(parts) != 2 or not all(p.strip() for p in parts):
        await update.message.reply_text(
            "Формат команды:\n/v bo3 Team A vs Team B"
        )
        return

    if chat.id in GAMES:
        await update.message.reply_text(
            "В этом чате уже есть активное вето. Используй /cancelveto."
        )
        return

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

    GAMES[chat.id] = {
        "format": match_format.upper(),
        "turns": turns[match_format],
        "teams": {
            "A": parts[0].strip(),
            "B": parts[1].strip(),
        },
        "captains": {
            "A": None,
            "B": None,
        },
        "remaining": MAPS.copy(),
        "bans": [],
        "picks": [],
        "sides": {},
        "turn_index": 0,
        "phase": "waiting",
        "current_team": None,
        "pending_map": None,
    }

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

    if len(parts) != 2 or not all(p.strip() for p in parts):
        await update.message.reply_text(
            "Формат:\n"
            "/v GOAT vs TEAM 2\n"
            "/v bo3 GOAT vs TEAM 2"
        )
        return

    team_a = parts[0].strip()
    team_b = parts[1].strip()

    if match_format:
        GAMES[chat.id] = create_game(
            team_a, team_b, match_format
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


async def captain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    if chat_id not in GAMES:
        await update.message.reply_text(
            "Сначала создай вето командой /veto."
        )
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text(
            "Используй /captain A или /captain B."
        )
        return

    team = context.args[0].upper()
    game = GAMES[chat_id]

    if game["captains"][team] is not None:
        await update.message.reply_text(
            "Капитан этой команды уже зарегистрирован."
        )
        return

    if user_id in game["captains"].values():
        await update.message.reply_text(
            "Ты уже зарегистрирован капитаном другой команды."
        )
        return

    game["captains"][team] = user_id

    await update.message.reply_text(
        f"✅ Ты зарегистрирован капитаном команды "
        f"{team_name(game, team)}."
    )

    if all(game["captains"].values()):
        await show_turn(chat_id, context, game)


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat_id
    user_id = query.from_user.id
    
    if query.data.startswith("format:"):
        pending = context.chat_data.get("pending_veto")

        if not pending:
            await query.edit_message_text(
                "Создание этого матча уже отменено."
            )
            return

        if user_id != pending["creator"]:
            await query.answer(
                "Выбрать формат может только создатель матча.",
                show_alert=True,
            )
            return

        if chat_id in GAMES:
            await query.edit_message_text(
                "В этом чате уже есть активное вето."
            )
            context.chat_data.pop("pending_veto", None)
            return

        match_format = query.data.split(":")[1]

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
        await query.edit_message_text("Это вето уже неактивно.")
        return

    game = GAMES[chat_id]

    if game["phase"] == "side":
        if user_id != game["captains"][game["side_team"]]:
            await query.answer(
                "Сейчас ход другого капитана.",
                show_alert=True,
            )
            return

        side = query.data.split(":")[1]
        map_name = game["pending_map"]
        team = game["side_team"]

        game["sides"][map_name] = {
            "team": team,
            "side": side,
        }

        game["turn_index"] += 1
        game["phase"] = "waiting"

        await query.edit_message_text(
            f"✅ {team_name(game, team)} начинает за {side} "
            f"на карте {map_name}."
        )

        await show_turn(chat_id, context, game)
        return

    if game["phase"] not in ("ban", "pick"):
        await query.edit_message_text("Сейчас ход недоступен.")
        return

    turns = game["turns"]
    action, team = turns[game["turn_index"]]

    if user_id != game["captains"][team]:
        await query.answer(
            "Сейчас ход капитана другой команды.",
            show_alert=True,
        )
        return

    try:
        map_index = int(query.data.split(":")[1])
        map_name = MAPS[map_index]
    except (ValueError, IndexError):
        return

    if map_name not in game["remaining"]:
        await query.answer(
            "Эта карта уже недоступна.",
            show_alert=True,
        )
        return

    game["remaining"].remove(map_name)
        if action == "ban":
            game["bans"].append(map_name)
            game["ban_records"].append({
                "team": team,
                "map": map_name,
            })
            game["turn_index"] += 1

            await query.edit_message_text(
                f"🚫 {team_name(game, team)} забанила {map_name}."
            )

            await show_turn(chat_id, context, game)
            return

    game["picks"].append({
        "team": team,
        "map": map_name,
    })

    game["pending_map"] = map_name
    game["side_team"] = opposite(team)
    game["phase"] = "side"

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("CT", callback_data="side:CT"),
            InlineKeyboardButton("T", callback_data="side:T"),
        ]
    ])

    await query.edit_message_text(
        f"🗺 {team_name(game, team)} выбрала {map_name}!\n\n"
        f"Теперь {team_name(game, opposite(team))} выбирает сторону:",
        reply_markup=keyboard,
    )

async def cancel_veto(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    chat_id = update.effective_chat.id

    if chat_id in GAMES:
        del GAMES[chat_id]
        await update.message.reply_text("Вето отменено.")
    else:
        await update.message.reply_text("Активного вето нет.")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Я бот для veto CS2 BO3.\n\n"
        "Создай вето в группе:\n"
        "/veto Team A vs Team B\n\n"
        "Затем капитаны регистрируются:\n"
        "/captain A\n"
        "/captain B\n\n"
        "Отменить вето: /cancelveto"
    )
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

    if len(context.args) != 1 or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text(
            "Используй: /result A или /result B"
        )
        return

    winner = context.args[0].upper()

    if user_id not in (
        game["captains"]["A"],
        game["captains"]["B"],
    ):
        await update.message.reply_text(
            "Результат может записать только капитан."
        )
        return

    if game.get("result_saved"):
        await update.message.reply_text(
            "Результат этого матча уже записан."
        )
        return

    loser = "B" if winner == "A" else "A"

    for team in (winner, loser):
        name = team_name(game, team)

        if name not in STATS:
            STATS[name] = {
                "matches": 0,
                "wins": 0,
                "losses": 0,
                "picks": {},
                "bans": {},
            }

    STATS[team_name(game, winner)]["matches"] += 1
    STATS[team_name(game, winner)]["wins"] += 1

    STATS[team_name(game, loser)]["matches"] += 1
    STATS[team_name(game, loser)]["losses"] += 1

    for pick in game["picks"]:
        name = team_name(game, pick["team"])
        map_name = pick["map"]

        STATS[name]["picks"][map_name] = (
            STATS[name]["picks"].get(map_name, 0) + 1
        )

    for ban in game["ban_records"]:
    name = team_name(game, ban["team"])
    map_name = ban["map"]

    STATS[name]["bans"][map_name] = (
        STATS[name]["bans"].get(map_name, 0) + 1
    )

    save_stats()
    game["result_saved"] = True

    await update.message.reply_text(
        f"🏆 Победитель: {team_name(game, winner)}!\n"
        "Статистика обновлена."
    )


async def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("v", veto))
    app.add_handler(CommandHandler("veto", veto))
    app.add_handler(CommandHandler("captain", captain))
    app.add_handler(CommandHandler("c", captain))
    app.add_handler(CommandHandler("cancelveto", cancel_veto))
    app.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(CommandHandler("result", result))
    application.add_handler(CommandHandler("r", result))
    application.add_handler(CommandHandler("stat", stat))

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
