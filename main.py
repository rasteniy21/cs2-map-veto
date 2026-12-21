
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
    "Ancient", "Anubis", "Cache", "Dust II",
    "Inferno", "Mirage", "Nuke"
]

STATS_FILE = "stats.json"
HISTORY_FILE = "history.json"
TEAMS_FILE = "teams.json"

GAMES = {}
PENDING_VETO = {}
PENDING_RESET = set()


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
    if matches == 0:
        return 0
    return round(data.get("wins", 0) / matches * 100, 1)


def is_admin(member):
    return member.status in ("administrator", "creator")


async def check_admin(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if chat.type not in ("group", "supergroup"):
        return False

    member = await context.bot.get_chat_member(chat.id, user.id)
    return is_admin(member)


def format_keyboard(options, prefix, columns=2):
    buttons = []
    row = []

    for option in options:
        row.append(
            InlineKeyboardButton(
                option,
                callback_data=f"{prefix}:{option}"
            )
        )
        if len(row) == columns:
            buttons.append(row)
            row = []

    if row:
        buttons.append(row)

    return InlineKeyboardMarkup(buttons)


def create_game(chat_id, team_a, team_b, match_format):
    sequences = {
        "bo1": [
            ("ban", "A"), ("ban", "B"),
            ("ban", "A"), ("ban", "B"),
            ("ban", "A"), ("ban", "B"),
        ],
        "bo3": [
            ("ban", "A"), ("ban", "B"),
            ("pick", "A"), ("pick", "B"),
            ("ban", "A"), ("ban", "B"),
        ],
        "bo5": [
            ("ban", "A"), ("ban", "B"),
            ("pick", "A"), ("pick", "B"),
            ("pick", "A"), ("pick", "B"),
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
        "captains": {"A": None, "B": None},
        "awaiting_side": None,
        "finished": False,
    }


def team_name(game, side):
    return game["team_a"] if side == "A" else game["team_b"]


def opposite(side):
    return "B" if side == "A" else "A"


async def show_turn(chat_id, context):
    game = GAMES.get(chat_id)
    if not game:
        return

    if game["turn_index"] >= len(game["turns"]):
        game["finished"] = True

        maps_text = ""
        for index, pick in enumerate(game["picks"], start=1):
            side = game["sides"].get(pick["map"], "не выбрана")
            maps_text += (
                f"\n{index}. {pick['map']} — "
                f"{pick['team']} (сторона: {side})"
            )

        decider = game["remaining"][0] if game["remaining"] else "—"

        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                "🏁 ВЕТО ЗАВЕРШЕНО!\n\n"
                f"⚔️ {game['team_a']} vs {game['team_b']}\n"
                f"Формат: {game['format'].upper()}\n\n"
                f"🗺 Выбранные карты:{maps_text}\n\n"
                f"🎯 Decider: {decider}\n"
                "🔪 Сторона на decider определяется ножевым раундом."
            )
        )
        return

    action, side = game["turns"][game["turn_index"]]
    team = team_name(game, side)

    action_text = "банит" if action == "ban" else "выбирает"

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"🎮 {game['format'].upper()}\n\n"
            f"Команда {team} {action_text} карту.\n"
            f"Осталось карт: {len(game['remaining'])}"
        ),
        reply_markup=format_keyboard(
            game["remaining"], "map", columns=2
        )
    )


async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Создавай вето в групповом чате."
        )
        return

    if chat.id in GAMES or chat.id in PENDING_VETO:
        await update.message.reply_text(
            "В этом чате уже есть активное создание или вето."
        )
        return

    if not TEAMS:
        await update.message.reply_text(
            "Список команд пока пуст.\n"
            "Сначала зарегистрируй команды:\n"
            "/registerteam Название"
        )
        return

    match_format = None

    if context.args:
        match_format = context.args[0].lower()

        if match_format not in ("bo1", "bo3", "bo5"):
            await update.message.reply_text(
                "Используй: /v или /v bo1, /v bo3, /v bo5"
            )
            return

    PENDING_VETO[chat.id] = {
        "format": match_format,
        "team_a": None,
        "team_b": None,
    }

    if match_format:
        await ask_team(chat.id, context, "A")
    else:
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("BO1", callback_data="format:bo1"),
                InlineKeyboardButton("BO3", callback_data="format:bo3"),
                InlineKeyboardButton("BO5", callback_data="format:bo5"),
            ]
        ])

        await update.message.reply_text(
            "Выбери формат матча:",
            reply_markup=keyboard
        )


async def ask_team(chat_id, context, side):
    pending = PENDING_VETO.get(chat_id)
    if not pending:
        return

    available = TEAMS.copy()

    if side == "B" and pending["team_a"]:
        available = [
            team for team in available
            if team.lower() != pending["team_a"].lower()
        ]

    if not available:
        await context.bot.send_message(
            chat_id,
            "Нет доступных команд для выбора."
        )
        PENDING_VETO.pop(chat_id, None)
        return

    buttons = []
    row = []

    for index, team in enumerate(available):
        row.append(
            InlineKeyboardButton(
                team,
                callback_data=f"team:{side}:{TEAMS.index(team)}"
            )
        )

        if len(row) == 2:
            buttons.append(row)
            row = []

    if row:
        buttons.append(row)

    label = "первую" if side == "A" else "вторую"

    await context.bot.send_message(
        chat_id,
        f"Выбери {label} команду:",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def registerteam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Использование: /registerteam Название"
        )
        return

    name = " ".join(context.args).strip()

    if len(name) > 40:
        await update.message.reply_text(
            "Название команды слишком длинное. Максимум 40 символов."
        )
        return

    if any(team.lower() == name.lower() for team in TEAMS):
        await update.message.reply_text(
            "Эта команда уже зарегистрирована."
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

    for index, name in enumerate(TEAMS, start=1):
        lines.append(f"{index}. {name}")

    await update.message.reply_text("\n".join(lines))


async def captain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user

    if chat_id not in GAMES:
        await update.message.reply_text("Сначала создай вето.")
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text(
            "Использование: /captain A или /captain B"
        )
        return

    side = context.args[0].upper()
    game = GAMES[chat_id]

    game["captains"][side] = user.id

    await update.message.reply_text(
        f"👤 {user.first_name} назначен капитаном команды "
        f"{team_name(game, side)}."
    )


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
            "Использование: /result A или /result B"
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
        picked_team = pick["team"]
        stats = get_team_stats(picked_team)
        stats["picks"][pick["map"]] = (
            stats["picks"].get(pick["map"], 0) + 1
        )

    for map_name in game["banned"]:
        # Баны учитываются по команде, которая их сделала.
        pass

    save_stats()

    HISTORY.append({
        "team_a": game["team_a"],
        "team_b": game["team_b"],
        "winner": winner,
        "format": game["format"],
        "picks": game["picks"],
        "banned": game["banned"],
        "date": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
    })

    save_history()

    await update.message.reply_text(
        "🏆 РЕЗУЛЬТАТ ЗАПИСАН!\n\n"
        f"🥇 Победитель: {winner}\n"
        f"🥈 Проигравший: {loser}\n\n"
        "Статистика обновлена."
    )

    del GAMES[chat_id]


async def stat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text("Статистика пока пустая.")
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


async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not STATS:
        await update.message.reply_text("Статистика пока пустая.")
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

    for index, (name, data) in enumerate(ranking, start=1):
        lines.append(
            f"{index}. {name} — "
            f"{data.get('wins', 0)} побед, "
            f"{get_winrate(data)}% WR"
        )

    await update.message.reply_text("\n".join(lines))


async def team(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Использование: /team Название"
        )
        return

    name = " ".join(context.args).strip()

    actual_name = next(
        (item for item in STATS if item.lower() == name.lower()),
        None
    )

    if actual_name is None:
        actual_name = next(
            (item for item in TEAMS if item.lower() == name.lower()),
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

    lines.append("\n📋 Последние матчи:")

    recent = [
        item for item in reversed(HISTORY)
        if actual_name in (item["team_a"], item["team_b"])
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

    save_stats()
    await update.message.reply_text("\n".join(lines))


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


async def resetstat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_admin(update, context):
        await update.message.reply_text(
            "Сбрасывать статистику могут только администраторы."
        )
        return

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Да, сбросить", callback_data="reset:yes"),
            InlineKeyboardButton("Отмена", callback_data="reset:no"),
        ]
    ])

    await update.message.reply_text(
        "⚠️ Ты действительно хочешь сбросить всю статистику и историю матчей?",
        reply_markup=keyboard
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🤖 КОМАНДЫ БОТА\n\n"
        "🎮 ВЕТО\n"
        "/v — создать вето\n"
        "/v bo1 — создать BO1\n"
        "/v bo3 — создать BO3\n"
        "/v bo5 — создать BO5\n"
        "/captain A — назначить капитана A\n"
        "/captain B — назначить капитана B\n"
        "/cancelveto — отменить вето\n\n"
        "🏆 РЕЗУЛЬТАТЫ\n"
        "/result A — победила команда A\n"
        "/result B — победила команда B\n"
        "/r A или /r B — короткая команда результата\n\n"
        "👥 КОМАНДЫ\n"
        "/registerteam Название — регистрация команды\n"
        "/teams — список команд\n"
        "/team Название — профиль команды\n\n"
        "📊 СТАТИСТИКА\n"
        "/stat — общая статистика\n"
        "/top — топ-10 команд\n"
        "/history — последние 10 матчей\n"
        "/history 20 — последние 20 матчей\n"
        "/resetstat — сброс статистики (администратор)\n"
    )

    await update.message.reply_text(text)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await help_command(update, context)


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat_id
    data = query.data

    if data.startswith("format:"):
        pending = PENDING_VETO.get(chat_id)
        if not pending:
            return

        match_format = data.split(":", 1)[1]

        if match_format not in ("bo1", "bo3", "bo5"):
            return

        pending["format"] = match_format
        await query.edit_message_text(
            f"Формат выбран: {match_format.upper()}"
        )
        await ask_team(chat_id, context, "A")
        return

    if data.startswith("team:"):
        pending = PENDING_VETO.get(chat_id)
        if not pending:
            return

        parts = data.split(":")
        if len(parts) != 3:
            return

        side = parts[1]

        try:
            index = int(parts[2])
            selected = TEAMS[index]
        except (ValueError, IndexError):
            return

        if side == "A":
            pending["team_a"] = selected
            await query.edit_message_text(
                f"Первая команда: {selected}"
            )
            await ask_team(chat_id, context, "B")
            return

        if side == "B":
            if selected.lower() == pending["team_a"].lower():
                await query.answer(
                    "Нужно выбрать другую команду.",
                    show_alert=True
                )
                return

            pending["team_b"] = selected

            team_a = pending["team_a"]
            team_b = pending["team_b"]
            match_format = pending["format"]

            PENDING_VETO.pop(chat_id, None)

            create_game(chat_id, team_a, team_b, match_format)

            await query.edit_message_text(
                f"✅ Матч создан!\n\n"
                f"⚔️ {team_a} vs {team_b}\n"
                f"Формат: {match_format.upper()}"
            )

            await show_turn(chat_id, context)
            return

    if data.startswith("map:"):
        game = GAMES.get(chat_id)
        if not game or game["finished"]:
            return

        map_name = data.split(":", 1)[1]

        if map_name not in game["remaining"]:
            await query.answer("Эта карта уже выбрана или забанена.")
            return

        if game["awaiting_side"]:
            return

        action, side = game["turns"][game["turn_index"]]
        current_team = team_name(game, side)

        game["remaining"].remove(map_name)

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

        game["picks"].append({
            "map": map_name,
            "team": current_team,
        })

        game["awaiting_side"] = opposite(side)

        await query.edit_message_text(
            f"🗺 {current_team} выбрала {map_name}"
        )

        choosing_team = team_name(game, game["awaiting_side"])

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("CT", callback_data="side:CT"),
                InlineKeyboardButton("T", callback_data="side:T"),
            ]
        ])

        await context.bot.send_message(
            chat_id,
            f"Какую сторону выбирает {choosing_team} на карте {map_name}?",
            reply_markup=keyboard
        )
        return

    if data.startswith("side:"):
        game = GAMES.get(chat_id)
        if not game or not game["awaiting_side"]:
            return

        chosen_side = data.split(":", 1)[1]

        if chosen_side not in ("CT", "T"):
            return

        pick = game["picks"][-1]
        game["sides"][pick["map"]] = chosen_side
        game["awaiting_side"] = None
        game["turn_index"] += 1

        await query.edit_message_text(
            f"✅ Сторона выбрана: {chosen_side}"
        )

        await show_turn(chat_id, context)
        return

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

        await query.edit_message_text(
            "✅ Статистика и история матчей сброшены."
        )
        return

    if data == "reset:no":
        await query.edit_message_text("Сброс отменён.")
        return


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
