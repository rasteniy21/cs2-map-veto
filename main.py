
import os
import re
import json
import asyncio
import logging

import asyncpg

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)

TOKEN = os.environ["BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
BASE_URL = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
PORT = int(os.environ.get("PORT", "10000"))

DB_POOL = None

MAPS = [
    "Ancient", "Anubis", "Cache", "Dust II",
    "Inferno", "Mirage", "Nuke"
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
PENDING_VETO = {}
PENDING_RESET = {}


# =====================================================
# БАЗА ДАННЫХ
# =====================================================

def normalize_name(name):
    return " ".join(name.casefold().split())


async def ensure_team(chat_id, name, user_id=None):
    """
    Создаёт команду или возвращает уже существующую.
    normalized_name — GENERATED COLUMN, поэтому не вставляем его вручную.
    """
    name = name.strip()

    async with DB_POOL.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO public.registered_teams
                (id, name, registered_by, chat_id)
            VALUES
                (nextval('public.registered_teams_id_seq'), $1, $2, $3)
            ON CONFLICT (chat_id, normalized_name)
            DO UPDATE SET name = public.registered_teams.name
            RETURNING id, name, normalized_name, chat_id
            """,
            name,
            user_id,
            chat_id,
        )

    return dict(row)


async def get_teams(chat_id):
    async with DB_POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, name, normalized_name
            FROM public.registered_teams
            WHERE chat_id = $1
            ORDER BY name
            """,
            chat_id,
        )

    return [dict(row) for row in rows]


async def get_team_by_name(chat_id, name):
    normalized = normalize_name(name)

    async with DB_POOL.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, name, normalized_name, chat_id
            FROM public.registered_teams
            WHERE chat_id = $1 AND normalized_name = $2
            """,
            chat_id,
            normalized,
        )

    return dict(row) if row else None


async def get_team_stats(team_id):
    async with DB_POOL.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT wins, losses, matches, picks, bans
            FROM public.team_stats
            WHERE team_id = $1
            """,
            team_id,
        )

    if not row:
        return {
            "matches": 0,
            "wins": 0,
            "losses": 0,
            "picks": {},
            "bans": {},
        }

    return {
        "matches": row["matches"] or 0,
        "wins": row["wins"] or 0,
        "losses": row["losses"] or 0,
        "picks": row["picks"] or {},
        "bans": row["bans"] or {},
    }


async def change_stats(
    team_id, matches=0, wins=0, losses=0, picks=None, bans=None
):
    picks = picks or {}
    bans = bans or {}

    async with DB_POOL.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO public.team_stats
                (team_id, wins, losses, matches, picks, bans, updated_at, chat_id)
            SELECT
                id, $2, $3, $4, $5::jsonb, $6::jsonb, NOW(), chat_id
            FROM public.registered_teams
            WHERE id = $1
            ON CONFLICT (team_id)
            DO UPDATE SET
                wins = public.team_stats.wins + EXCLUDED.wins,
                losses = public.team_stats.losses + EXCLUDED.losses,
                matches = public.team_stats.matches + EXCLUDED.matches,
                updated_at = NOW()
            """,
            team_id,
            wins,
            losses,
            matches,
            json.dumps(picks),
            json.dumps(bans),
        )

        for column, values in (("picks", picks), ("bans", bans)):
            for map_name, count in values.items():
                await conn.execute(
                    f"""
                    UPDATE public.team_stats
                    SET {column} = jsonb_set(
                        COALESCE({column}, '{{}}'::jsonb),
                        ARRAY[$2],
                        to_jsonb(
                            COALESCE(({column}->>$2)::int, 0) + $3
                        ),
                        true
                    ),
                    updated_at = NOW()
                    WHERE team_id = $1
                    """,
                    team_id,
                    map_name,
                    count,
                )


async def get_global_stats():
    async with DB_POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                rt.normalized_name,
                MIN(rt.name) AS name,
                COALESCE(SUM(ts.matches), 0)::int AS matches,
                COALESCE(SUM(ts.wins), 0)::int AS wins,
                COALESCE(SUM(ts.losses), 0)::int AS losses
            FROM public.registered_teams rt
            LEFT JOIN public.team_stats ts ON ts.team_id = rt.id
            GROUP BY rt.normalized_name
            ORDER BY wins DESC, matches DESC
            """
        )

    result = {}

    for row in rows:
        result[row["normalized_name"]] = {
            "name": row["name"],
            "matches": row["matches"],
            "wins": row["wins"],
            "losses": row["losses"],
            "picks": {},
            "bans": {},
        }

    async with DB_POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT rt.normalized_name, ts.picks, ts.bans
            FROM public.registered_teams rt
            JOIN public.team_stats ts ON ts.team_id = rt.id
            """
        )

    for row in rows:
        target = result.get(row["normalized_name"])
        if not target:
            continue

        for map_name, count in (row["picks"] or {}).items():
            target["picks"][map_name] = (
                target["picks"].get(map_name, 0) + int(count)
            )

        for map_name, count in (row["bans"] or {}).items():
            target["bans"][map_name] = (
                target["bans"].get(map_name, 0) + int(count)
            )

    return result


async def save_match(game, winner):
    async with DB_POOL.acquire() as conn:
        async with conn.transaction():
            for side in ("A", "B"):
                team_id = game[f"team_{side.lower()}_id"]
                is_winner = side == winner

                picks = {}
                bans = {}

                for item in game["picks"]:
                    if item["team_id"] == team_id:
                        picks[item["map"]] = picks.get(item["map"], 0) + 1

                for item in game["banned"]:
                    if item["team_id"] == team_id:
                        bans[item["map"]] = bans.get(item["map"], 0) + 1

                old = await conn.fetchrow(
                    """
                    SELECT picks, bans
                    FROM public.team_stats
                    WHERE team_id = $1
                    FOR UPDATE
                    """,
                    team_id,
                )

                old_picks = dict(old["picks"] or {}) if old else {}
                old_bans = dict(old["bans"] or {}) if old else {}

                for map_name, count in picks.items():
                    old_picks[map_name] = old_picks.get(map_name, 0) + count

                for map_name, count in bans.items():
                    old_bans[map_name] = old_bans.get(map_name, 0) + count

                await conn.execute(
                    """
                    INSERT INTO public.team_stats
                        (team_id, wins, losses, matches, picks, bans,
                         updated_at, chat_id)
                    VALUES ($1, $2, $3, 1, $4::jsonb, $5::jsonb, NOW(), $6)
                    ON CONFLICT (team_id)
                    DO UPDATE SET
                        wins = public.team_stats.wins + EXCLUDED.wins,
                        losses = public.team_stats.losses + EXCLUDED.losses,
                        matches = public.team_stats.matches + 1,
                        picks = EXCLUDED.picks,
                        bans = EXCLUDED.bans,
                        updated_at = NOW()
                    """,
                    team_id,
                    1 if is_winner else 0,
                    0 if is_winner else 1,
                    json.dumps(old_picks),
                    json.dumps(old_bans),
                    game["chat_id"],
                )

            details = {
                "picks": game["picks"],
                "banned": game["banned"],
                "sides": game["sides"],
            }

            await conn.execute(
                """
                INSERT INTO public.match_history
                    (id, team_a_id, team_b_id, winner_team_id,
                     veto_format, played_at, details, chat_id)
                VALUES (
                    nextval('public.match_history_id_seq'),
                    $1, $2, $3, $4, NOW(), $5::jsonb, $6
                )
                """,
                game["team_a_id"],
                game["team_b_id"],
                game[f"team_{winner.lower()}_id"],
                game["format"],
                json.dumps(details),
                game["chat_id"],
            )


async def get_global_history(amount=10, team_ids=None):
    async with DB_POOL.acquire() as conn:
        if team_ids:
            rows = await conn.fetch(
                """
                SELECT
                    a.name AS team_a,
                    b.name AS team_b,
                    w.name AS winner,
                    h.veto_format,
                    h.played_at,
                    h.details
                FROM public.match_history h
                JOIN public.registered_teams a ON a.id = h.team_a_id
                JOIN public.registered_teams b ON b.id = h.team_b_id
                JOIN public.registered_teams w ON w.id = h.winner_team_id
                WHERE h.team_a_id = ANY($1::bigint[])
                   OR h.team_b_id = ANY($1::bigint[])
                ORDER BY h.played_at DESC
                LIMIT $2
                """,
                team_ids,
                amount,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT
                    a.name AS team_a,
                    b.name AS team_b,
                    w.name AS winner,
                    h.veto_format,
                    h.played_at,
                    h.details
                FROM public.match_history h
                JOIN public.registered_teams a ON a.id = h.team_a_id
                JOIN public.registered_teams b ON b.id = h.team_b_id
                JOIN public.registered_teams w ON w.id = h.winner_team_id
                ORDER BY h.played_at DESC
                LIMIT $1
                """,
                amount,
            )

    return [dict(row) for row in rows]


# =====================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================

def team_name(game, side):
    return game[f"team_{side.lower()}"]


def opposite(side):
    return "B" if side == "A" else "A"


def get_winrate(data):
    matches = data.get("matches", 0)
    if not matches:
        return 0
    return round(data.get("wins", 0) / matches * 100, 1)


async def check_admin(update, context):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return False

    member = await context.bot.get_chat_member(chat.id, user.id)
    return member.status in ("administrator", "creator")


# =====================================================
# СОЗДАНИЕ МАТЧА
# =====================================================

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
        "chat_id": chat_id,
        "team_a": team_a["name"],
        "team_b": team_b["name"],
        "team_a_id": team_a["id"],
        "team_b_id": team_b["id"],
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


# =====================================================
# КЛАВИАТУРЫ
# =====================================================

def team_keyboard(available, side):
    buttons = []
    row = []

    for team in available:
        row.append(
            InlineKeyboardButton(
                team["name"],
                callback_data=f"team:{side}:{team['id']}"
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


async def ask_team(chat_id, context, side):
    pending = PENDING_VETO.get(chat_id)
    if not pending:
        return

    available = await get_teams(chat_id)

    if side == "B" and pending.get("team_a_id"):
        available = [
            team for team in available
            if team["id"] != pending["team_a_id"]
        ]

    if not available:
        await context.bot.send_message(chat_id, "Нет доступных команд.")
        PENDING_VETO.pop(chat_id, None)
        return

    label = "первую" if side == "A" else "вторую"

    await context.bot.send_message(
        chat_id,
        f"Выбери {label} команду:",
        reply_markup=team_keyboard(available, side),
    )


# =====================================================
# ВЕТО
# =====================================================

async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Создавай вето в групповом чате.")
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
        sides = re.split(r"\s+vs\s+", args, flags=re.IGNORECASE)

        if len(sides) != 2 or not all(s.strip() for s in sides):
            await update.message.reply_text(
                "Примеры:\n"
                "/v\n"
                "/v 1 vs 2\n"
                "/v bo1 1 vs 2\n"
                "/v bo3 GOAT vs TEAM 2"
            )
            return

        team_a_name = sides[0].strip()
        team_b_name = sides[1].strip()

        if normalize_name(team_a_name) == normalize_name(team_b_name):
            await update.message.reply_text("Нужно указать две разные команды.")
            return

        team_a = await ensure_team(
            chat.id, team_a_name, update.effective_user.id
        )
        team_b = await ensure_team(
            chat.id, team_b_name, update.effective_user.id
        )

    elif not await get_teams(chat.id):
        await update.message.reply_text(
            "Список команд пуст. Сначала используй /registerteam."
        )
        return

    PENDING_VETO[chat.id] = {
        "format": match_format,
        "team_a_id": team_a["id"] if team_a else None,
    }

    if match_format is None:
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("BO1", callback_data="format:bo1"),
            InlineKeyboardButton("BO3", callback_data="format:bo3"),
            InlineKeyboardButton("BO5", callback_data="format:bo5"),
        ]])

        await update.message.reply_text(
            "Выбери формат матча:",
            reply_markup=keyboard,
        )

        PENDING_VETO[chat.id]["manual_teams"] = (
            [team_a, team_b] if team_a and team_b else None
        )
        return

    if team_a and team_b:
        PENDING_VETO.pop(chat.id, None)
        create_game(chat.id, team_a, team_b, match_format)

        await update.message.reply_text(
            f"✅ Матч создан!\n\n"
            f"⚔️ {team_a['name']} vs {team_b['name']}\n"
            f"Формат: {match_format.upper()}\n\n"
            "Капитаны должны назначить себя через /c A и /c B."
        )
        await show_turn(chat.id, context)
        return

    await ask_team(chat.id, context, "A")


# =====================================================
# РЕГИСТРАЦИЯ КОМАНД
# =====================================================

async def registerteam(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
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

        chat = update.effective_chat

        if chat.type not in ("group", "supergroup"):
            await update.message.reply_text(
                "Регистрация доступна только в групповом чате."
            )
            return

        existing = await get_team_by_name(chat.id, name)

        if existing:
            await update.message.reply_text(
                "Такая команда уже зарегистрирована."
            )
            return

        team = await ensure_team(
            chat.id,
            name,
            update.effective_user.id,
        )

        await update.message.reply_text(
            f"✅ Команда {team['name']} зарегистрирована!"
        )

    except Exception:
        logging.exception("Ошибка регистрации команды")
        await update.message.reply_text(
            "❌ Ошибка регистрации. Подробности находятся в логах Render."
        )


async def teams(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        all_teams = await get_teams(update.effective_chat.id)

        if not all_teams:
            await update.message.reply_text(
                "Пока нет зарегистрированных команд."
            )
            return

        lines = ["📋 ЗАРЕГИСТРИРОВАННЫЕ КОМАНДЫ\n"]

        for i, team in enumerate(all_teams, 1):
            lines.append(f"{i}. {team['name']}")

        await update.message.reply_text("\n".join(lines))

    except Exception:
        logging.exception("Ошибка получения списка команд")
        await update.message.reply_text("❌ Не удалось получить список команд.")


# =====================================================
# КАПИТАНЫ
# =====================================================

async def captain(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    game = GAMES.get(chat_id)

    if not game:
        await update.message.reply_text("Сначала создай вето.")
        return

    if game["finished"]:
        await update.message.reply_text("Вето уже завершено.")
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text("Использование: /c A или /c B")
        return

    side = context.args[0].upper()

    if game["captains"][opposite(side)] == user.id:
        await update.message.reply_text("Ты уже капитан другой команды.")
        return

    if game["captains"][side] is not None and game["captains"][side] != user.id:
        await update.message.reply_text("У этой команды уже есть капитан.")
        return

    game["captains"][side] = user.id

    user_name = user.first_name or user.username or str(user.id)

    await update.message.reply_text(
        f"👤 {user_name} назначен капитаном {team_name(game, side)}."
    )

    if game["turn_index"] < len(game["turns"]):
        current_side = game["turns"][game["turn_index"]][1]

        if current_side == side and not game["awaiting_side"]:
            await show_turn(chat_id, context)


# =====================================================
# ОТМЕНА ВЕТО
# =====================================================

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


# =====================================================
# ХОД ВЕТО
# =====================================================


async def show_turn(chat_id, context):
    game = GAMES.get(chat_id)

    if not game or game["finished"] or game["awaiting_side"]:
        return

    if game["turn_index"] >= len(game["turns"]):
        game["finished"] = True

        await context.bot.send_message(
            chat_id,
            "🏁 ВЕТО ЗАВЕРШЕНО!\n\n"
            f"⚔️ {game['team_a']} vs {game['team_b']}\n"
            f"Формат: {game['format'].upper()}\n\n"
            "Результаты карт ниже:"
        )

        # Отправляем каждую выбранную карту отдельно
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

            try:
                await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=MAP_IMAGES[map_name],
                    caption=caption,
                )
            except Exception:
                logging.exception(
                    "Ошибка отправки изображения: %s",
                    map_name,
                )
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=caption,
                )

        # Отправляем Decider
        decider = (
            game["remaining"][0]
            if game["remaining"]
            else "—"
        )

        if decider in MAP_IMAGES:
            try:
                await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=MAP_IMAGES[decider],
                    caption=(
                        f"🏆 DECIDER: {decider.upper()}\n\n"
                        "🔪 Сторона определяется ножевым раундом."
                    ),
                )
            except Exception:
                logging.exception(
                    "Ошибка отправки Decider: %s",
                    decider,
                )
                await context.bot.send_message(
                    chat_id,
                    f"🏆 DECIDER: {decider}"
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
            "/r B — победила команда B",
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
        reply_markup=map_keyboard(game["remaining"]),
    )


# =====================================================
# РЕЗУЛЬТАТ МАТЧА
# =====================================================

async def result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    game = GAMES.get(chat_id)

    if not game or not game["finished"]:
        await update.message.reply_text("Сначала нужно завершить вето.")
        return

    if not context.args or context.args[0].upper() not in ("A", "B"):
        await update.message.reply_text("Использование: /r A или /r B")
        return

    if user.id not in game["captains"].values():
        await update.message.reply_text(
            "Результат может записать только капитан одной из команд."
        )
        return

    winner_side = context.args[0].upper()
    winner = team_name(game, winner_side)
    loser = team_name(game, opposite(winner_side))

    try:
        await save_match(game, winner_side)
    except Exception:
        logging.exception("Не удалось сохранить матч в Neon")
        await update.message.reply_text(
            "❌ Не удалось сохранить результат в базу. Попробуй ещё раз."
        )
        return

    await update.message.reply_text(
        "🏆 РЕЗУЛЬТАТ ЗАПИСАН!\n\n"
        f"🥇 Победитель: {winner}\n"
        f"🥈 Проигравший: {loser}\n\n"
        "Статистика обновлена в Neon."
    )

    del GAMES[chat_id]


# =====================================================
# СТАТИСТИКА
# =====================================================

async def stat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        stats = await get_global_stats()

        if not stats:
            await update.message.reply_text("Статистика пока пустая.")
            return

        lines = ["📊 ОБЩАЯ СТАТИСТИКА\n"]

        for data in sorted(
            stats.values(),
            key=lambda item: (item["wins"], get_winrate(item)),
            reverse=True,
        ):
            lines.append(
                f"⚔️ {data['name']}\n"
                f"Матчи: {data['matches']} | "
                f"Победы: {data['wins']} | "
                f"Поражения: {data['losses']} | "
                f"Винрейт: {get_winrate(data)}%\n"
            )

        await update.message.reply_text("\n".join(lines))

    except Exception:
        logging.exception("Ошибка команды stat")
        await update.message.reply_text("❌ Ошибка получения статистики.")


async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        stats = await get_global_stats()

        if not stats:
            await update.message.reply_text("Статистика пока пустая.")
            return

        ranking = sorted(
            stats.values(),
            key=lambda item: (
                item["wins"],
                get_winrate(item),
                item["matches"],
            ),
            reverse=True,
        )[:10]

        lines = ["🏆 ТОП-10 КОМАНД\n"]

        for i, data in enumerate(ranking, 1):
            lines.append(
                f"{i}. {data['name']} — "
                f"{data['wins']} побед, "
                f"{get_winrate(data)}% WR"
            )

        await update.message.reply_text("\n".join(lines))

    except Exception:
        logging.exception("Ошибка команды top")
        await update.message.reply_text("❌ Ошибка получения рейтинга.")


async def team(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        if not context.args:
            await update.message.reply_text("Использование: /team Название")
            return

        name = " ".join(context.args).strip()
        normalized = normalize_name(name)
        stats = await get_global_stats()
        data = stats.get(normalized)

        if not data:
            await update.message.reply_text("Команда не найдена.")
            return

        async with DB_POOL.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id
                FROM public.registered_teams
                WHERE normalized_name = $1
                """,
                normalized,
            )

        team_ids = [row["id"] for row in rows]
        recent = await get_global_history(5, team_ids)

        lines = [
            f"👥 КОМАНДА {data['name']}\n",
            f"Матчи: {data['matches']}",
            f"Победы: {data['wins']}",
            f"Поражения: {data['losses']}",
            f"Винрейт: {get_winrate(data)}%",
            "\n🗺 Пики:",
        ]

        if data["picks"]:
            for map_name, count in sorted(data["picks"].items()):
                lines.append(f"{map_name}: {count}")
        else:
            lines.append("Пиков пока нет.")

        lines.append("\n🚫 Баны:")

        if data["bans"]:
            for map_name, count in sorted(data["bans"].items()):
                lines.append(f"{map_name}: {count}")
        else:
            lines.append("Банов пока нет.")

        lines.append("\n📋 Последние матчи:")

        if recent:
            for match in recent:
                won = normalize_name(match["winner"]) == normalized
                status = "🏆" if won else "❌"
                opponent = (
                    match["team_b"]
                    if normalize_name(match["team_a"]) == normalized
                    else match["team_a"]
                )
                date = match["played_at"].strftime("%d.%m.%Y %H:%M UTC")

                lines.append(f"{status} vs {opponent} — {date}")
        else:
            lines.append("Матчей пока нет.")

        await update.message.reply_text("\n".join(lines))

    except Exception:
        logging.exception("Ошибка команды team")
        await update.message.reply_text("❌ Ошибка получения команды.")


async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        amount = 10

        if context.args:
            try:
                amount = max(1, min(int(context.args[0]), 30))
            except ValueError:
                await update.message.reply_text(
                    "Использование: /history или /history 20"
                )
                return

        matches = await get_global_history(amount)

        if not matches:
            await update.message.reply_text("История матчей пуста.")
            return

        lines = [f"📜 ПОСЛЕДНИЕ {amount} МАТЧЕЙ\n"]

        for match in matches:
            date = match["played_at"].strftime("%d.%m.%Y %H:%M UTC")
            lines.append(
                f"⚔️ {match['team_a']} vs {match['team_b']}\n"
                f"🏆 Победитель: {match['winner']}\n"
                f"Формат: {match['veto_format'].upper()}\n"
                f"📅 {date}\n"
            )

        await update.message.reply_text("\n".join(lines))

    except Exception:
        logging.exception("Ошибка команды history")
        await update.message.reply_text("❌ Ошибка получения истории.")


# =====================================================
# СБРОС СТАТИСТИКИ
# =====================================================

async def resetstat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id

    if not await check_admin(update, context):
        await update.message.reply_text(
            "Сбрасывать статистику могут только администраторы групп."
        )
        return

    if context.args:
        name = " ".join(context.args).strip()
        normalized = normalize_name(name)

        async with DB_POOL.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id
                FROM public.registered_teams
                WHERE normalized_name = $1
                """,
                normalized,
            )

        team_ids = [row["id"] for row in rows]

        if not team_ids:
            await update.message.reply_text("Такая команда не найдена.")
            return

        PENDING_RESET[chat_id] = {
            "scope": "team",
            "normalized_name": normalized,
            "display_name": name,
            "team_ids": team_ids,
        }

        question = (
            f"⚠️ Сбросить ВСЮ статистику команды {name} "
            "во всех чатах?\n\n"
            "Регистрации команд останутся."
        )
    else:
        PENDING_RESET[chat_id] = {"scope": "chat"}

        question = (
            "⚠️ Сбросить статистику и историю матчей "
            "только в этом чате?"
        )

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Да, сбросить", callback_data="reset:yes"),
        InlineKeyboardButton("Отмена", callback_data="reset:no"),
    ]])

    await update.message.reply_text(
        question,
        reply_markup=keyboard,
    )


async def perform_reset(chat_id):
    pending = PENDING_RESET.get(chat_id)

    if not pending:
        return False

    async with DB_POOL.acquire() as conn:
        async with conn.transaction():
            if pending["scope"] == "chat":
                await conn.execute(
                    "DELETE FROM public.match_history WHERE chat_id = $1",
                    chat_id,
                )
                await conn.execute(
                    "DELETE FROM public.team_stats WHERE chat_id = $1",
                    chat_id,
                )
            else:
                team_ids = pending["team_ids"]

                await conn.execute(
                    """
                    DELETE FROM public.match_history
                    WHERE team_a_id = ANY($1::bigint[])
                       OR team_b_id = ANY($1::bigint[])
                       OR winner_team_id = ANY($1::bigint[])
                    """,
                    team_ids,
                )

                await conn.execute(
                    """
                    DELETE FROM public.team_stats
                    WHERE team_id = ANY($1::bigint[])
                    """,
                    team_ids,
                )

    return True


# =====================================================
# ПОМОЩЬ
# =====================================================

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 КОМАНДЫ БОТА\n\n"
        "🎮 ВЕТО\n"
        "/v — создать вето кнопками\n"
        "/v 1 vs 2 — создать матч\n"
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
        "/resetstat — сброс статистики этого чата\n"
        "/resetstat GOAT — сброс статистики GOAT во всех чатах"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await help_command(update, context)


# =====================================================
# КНОПКИ
# =====================================================

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat_id = query.message.chat_id
    data = query.data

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
        manual_teams = pending.get("manual_teams")

        if manual_teams:
            PENDING_VETO.pop(chat_id, None)
            create_game(chat_id, manual_teams[0], manual_teams[1], match_format)

            await query.answer()
            await query.edit_message_text(
                f"✅ Матч создан!\n\n"
                f"{manual_teams[0]['name']} vs {manual_teams[1]['name']}\n"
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
            team_id = int(parts[2])
        except ValueError:
            await query.answer("Неверная команда.")
            return

        async with DB_POOL.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, name, normalized_name
                FROM public.registered_teams
                WHERE id = $1 AND chat_id = $2
                """,
                team_id,
                chat_id,
            )

        if not row:
            await query.answer("Команда не найдена.")
            return

        selected = dict(row)

        if side == "A":
            pending["team_a_id"] = selected["id"]
            pending["team_a"] = selected

            await query.answer()
            await query.edit_message_text(
                f"Первая команда: {selected['name']}"
            )
            await ask_team(chat_id, context, "B")
            return

        if side == "B":
            if selected["id"] == pending.get("team_a_id"):
                await query.answer("Выбери другую команду.", show_alert=True)
                return

            team_a = pending.get("team_a")
            if not team_a:
                async with DB_POOL.acquire() as conn:
                    row_a = await conn.fetchrow(
                        """
                        SELECT id, name, normalized_name
                        FROM public.registered_teams
                        WHERE id = $1 AND chat_id = $2
                        """,
                        pending["team_a_id"],
                        chat_id,
                    )

                if not row_a:
                    await query.answer("Первая команда не найдена.")
                    return

                team_a = dict(row_a)

            match_format = pending.get("format")
            if match_format not in ("bo1", "bo3", "bo5"):
                await query.answer("Сначала выбери формат.", show_alert=True)
                return

            PENDING_VETO.pop(chat_id, None)
            create_game(chat_id, team_a, selected, match_format)

            await query.answer()
            await query.edit_message_text(
                f"✅ Матч создан!\n\n"
                f"{team_a['name']} vs {selected['name']}\n"
                f"Формат: {match_format.upper()}\n\n"
                "Капитаны должны назначить себя через /c A и /c B."
            )
            await show_turn(chat_id, context)
            return

        await query.answer()
        return

    if data.startswith("map:"):
        game = GAMES.get(chat_id)

        if not game or game["finished"]:
            await query.answer("Это вето уже завершено.")
            return

        if game["awaiting_side"]:
            await query.answer("Сначала нужно выбрать сторону.", show_alert=True)
            return

        if game["turn_index"] >= len(game["turns"]):
            await query.answer()
            return

        action, side = game["turns"][game["turn_index"]]

        if game["captains"][side] != query.from_user.id:
            await query.answer(
                "❌ Выбирать карту может только капитан своей команды.",
                show_alert=True,
            )
            return

        map_name = data.split(":", 1)[1]

        if map_name not in game["remaining"]:
            await query.answer(
                "Эта карта уже выбрана или забанена.",
                show_alert=True,
            )
            return

        await query.answer()
        current_team = team_name(game, side)
        current_team_id = game[f"team_{side.lower()}_id"]
        game["remaining"].remove(map_name)

        if action == "ban":
            game["banned"].append({
                "map": map_name,
                "team": current_team,
                "team_id": current_team_id,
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
            "team_id": current_team_id,
        })

        game["awaiting_side"] = opposite(side)
        choosing_team = team_name(game, game["awaiting_side"])

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("CT", callback_data="side:CT"),
            InlineKeyboardButton("T", callback_data="side:T"),
        ]])

        await query.edit_message_text(
            f"🗺 {current_team} выбрала {map_name}."
        )

        await context.bot.send_message(
            chat_id,
            f"Какую сторону выбирает {choosing_team} на карте {map_name}?",
            reply_markup=keyboard,
        )
        return

    if data.startswith("side:"):
        game = GAMES.get(chat_id)

        if not game or game["finished"] or not game["awaiting_side"]:
            await query.answer("Сейчас выбор стороны недоступен.")
            return

        side = game["awaiting_side"]

        if game["captains"][side] != query.from_user.id:
            await query.answer(
                "❌ Сторону может выбирать только капитан этой команды.",
                show_alert=True,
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

    if data in ("reset:yes", "reset:no"):
        pending = PENDING_RESET.get(chat_id)

        if not pending:
            await query.answer("Запрос на сброс уже недействителен.")
            return

        if not await check_admin(update, context):
            await query.answer(
                "Только администратор может сбросить статистику.",
                show_alert=True,
            )
            return

        if data == "reset:no":
            PENDING_RESET.pop(chat_id, None)
            await query.answer()
            await query.edit_message_text("Сброс отменён.")
            return

        try:
            await perform_reset(chat_id)
        except Exception:
            logging.exception("Ошибка сброса статистики")
            await query.answer(
                "Не удалось выполнить сброс.",
                show_alert=True,
            )
            return

        PENDING_RESET.pop(chat_id, None)
        await query.answer()

        if pending["scope"] == "team":
            message = (
                f"✅ Статистика команды {pending['display_name']} "
                "сброшена во всех чатах.\n"
                "Регистрации сохранены."
            )
        else:
            message = (
                "✅ Статистика и история матчей этого чата сброшены.\n"
                "Регистрации команд сохранены."
            )

        await query.edit_message_text(message)
        return

    await query.answer()


# =====================================================
# ОБРАБОТЧИК ОШИБОК
# =====================================================

async def error_handler(update, context):
    error = context.error

    logging.error(
        "Ошибка обработки Telegram update: %s",
        error,
        exc_info=(
            type(error),
            error,
            error.__traceback__,
        ) if error else None,
    )


# =====================================================
# ЗАПУСК
# =====================================================

async def run():
    global DB_POOL

    DB_POOL = await asyncpg.create_pool(
        DATABASE_URL,
        ssl="require",
        min_size=1,
        max_size=5,
    )

    app = Application.builder().token(TOKEN).build()

    app.add_error_handler(error_handler)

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

    try:
        await app.initialize()
        await app.start()

        await app.updater.start_webhook(
            listen="0.0.0.0",
            port=PORT,
            url_path="telegram",
            webhook_url=f"{BASE_URL}/telegram",
        )

        logging.info("Bot started with Neon database")
        await asyncio.Event().wait()

    finally:
        if app.updater.running:
            await app.updater.stop()

        if app.running:
            await app.stop()

        await app.shutdown()

        if DB_POOL:
            await DB_POOL.close()


def main():
    asyncio.run(run())


if __name__ == "__main__":
    main()
