import os
import asyncio
import random
import logging
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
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


def team_name(game, team):
    return game["teams"][team]


def opposite(team):
    return "B" if team == "A" else "A"


def make_veto_card(game, decider):
    W, H = 1200, 675

    img = Image.new("RGB", (W, H), "#101116")
    draw = ImageDraw.Draw(img)

    try:
        font_bold = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30
        )
        font_title = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48
        )
        font_small = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20
        )
    except OSError:
        font_bold = ImageFont.load_default()
        font_title = ImageFont.load_default()
        font_small = ImageFont.load_default()

    orange = "#FF641C"
    white = "#FFFFFF"
    muted = "#B7B7C0"

    # Верхняя часть
    draw.rectangle((0, 0, W, 12), fill=orange)
    draw.text((50, 35), "CS2 MAP VETO", font=font_bold, fill=orange)

    matchup = (
        f"{team_name(game, 'A')}  VS  "
        f"{team_name(game, 'B')}"
    )
    draw.text((50, 95), matchup, font=font_title, fill=white)

    draw.line((50, 175, 1150, 175), fill=orange, width=3)

    # Три карточки
    maps = [
        game["picks"]["A"],
        game["picks"]["B"],
        decider
    ]

    positions = [45, 425, 805]

    for index, (map_name, x) in enumerate(zip(maps, positions)):
        y = 215
        card_w = 350
        card_h = 355

        draw.rounded_rectangle(
            (x, y, x + card_w, y + card_h),
            radius=18,
            fill="#20212A",
            outline=orange,
            width=3
        )

        # Изображение карты
        try:
            url = MAP_IMAGES[map_name]
            with urllib.request.urlopen(url, timeout=6) as response:
                map_image = Image.open(
                    BytesIO(response.read())
                ).convert("RGB")

            map_image = ImageOps.fit(
                map_image,
                (310, 185)
            )

            img.paste(map_image, (x + 20, y + 20))

        except Exception:
            draw.rectangle(
                (x + 20, y + 20, x + 330, y + 205),
                fill="#343541"
            )

        if index < 2:
            team = "A" if index == 0 else "B"
            side_info = game["sides"][map_name]

            side_team = side_info["team"]
            side = side_info["side"]
            other_team = opposite(side_team)
            other_side = "T" if side == "CT" else "CT"

            label = f"PICK {index + 1}"
            details = (
                f"{team_name(game, team)}\n"
                f"{team_name(game, side_team)} — {side}\n"
                f"{team_name(game, other_team)} — {other_side}"
            )

        else:
            label = "DECIDER"
            details = "KNIFE ROUND"

        draw.text(
            (x + 20, y + 225),
            label,
            font=font_small,
            fill=orange
        )

        draw.text(
            (x + 20, y + 260),
            map_name.upper(),
            font=font_bold,
            fill=white
        )

        draw.multiline_text(
            (x + 20, y + 305),
            details,
            font=font_small,
            fill=muted,
            spacing=5
        )

    draw.text(
        (50, 620),
        "BLAST STYLE  |  COMPETITIVE MAP VETO",
        font=font_small,
        fill=orange
    )

    output = BytesIO()
    img.save(output, format="PNG")
    output.seek(0)

    return output

async def show_turn(chat_id, context, game):
    if game["captains"]["A"] is None or game["captains"]["B"] is None:
        await context.bot.send_message(
            chat_id,
            "Ожидаю регистрации обоих капитанов."
        )
        return

    
if game["turn_index"] >= len(TURNS):
    decider = game["remaining"][0]

    card = make_veto_card(game, decider)

    await context.bot.send_photo(
        chat_id=chat_id,
        photo=card,
        caption=(
            f"🏆 FINAL VETO\n"
            f"{team_name(game, 'A')} VS "
            f"{team_name(game, 'B')}"
        )
    )

    return


        for team in ("A", "B"):
            map_name = game["picks"][team]
            side_info = game["sides"][map_name]

            side_team = side_info["team"]
            side = side_info["side"]
            other_team = opposite(side_team)
            other_side = "T" if side == "CT" else "CT"

            caption = (
                f"🗺 {map_name.upper()}\n\n"
                f"{team_name(game, team)} — PICK\n"
                f"{team_name(game, side_team)} — {side}\n"
            )

            await context.bot.send_photo(
                chat_id=chat_id,
                photo=MAP_IMAGES[map_name],
                caption=caption
            )

        await context.bot.send_photo(
            chat_id=chat_id,
            photo=MAP_IMAGES[decider],
            caption = (
    f"🏆 DECIDER: {decider.upper()}\n\n"
    f"🔪 KNIFE ROUND"
            )
        )
        return

    action, team = TURNS[game["turn_index"]]
    game["phase"] = action
    game["current_team"] = team

    buttons = []

    for i, map_name in enumerate(MAPS):
        if map_name in game["remaining"]:
            buttons.append(
                InlineKeyboardButton(
                    map_name,
                    callback_data=f"{action}:{i}"
                )
            )

    keyboard = [
        buttons[i:i + 2]
        for i in range(0, len(buttons), 2)
    ]

    action_name = "БАНИТ" if action == "ban" else "ВЫБИРАЕТ КАРТУ"

    await context.bot.send_message(
        chat_id,
        f"🎮 {team_name(game, team)} — {action_name}",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def veto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "Создавай вето в групповом чате."
        )
        return

    text = " ".join(context.args)
    parts = text.split(" vs ")

    if len(parts) != 2 or not all(p.strip() for p in parts):
        await update.message.reply_text(
            "Формат команды:\n/veto Team A vs Team B"
        )
        return

    if chat.id in GAMES:
        await update.message.reply_text(
            "В этом чате уже есть активное вето. Используй /cancelveto."
        )
        return

    GAMES[chat.id] = {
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
        "picks": {},
        "sides": {},
        "turn_index": 0,
        "phase": "waiting",
        "current_team": None,
        "pending_map": None,
    }

    await update.message.reply_text(
        f"⚔️ ВЕТО BO3\n\n"
        f"Команда A: {parts[0].strip()}\n"
        f"Команда B: {parts[1].strip()}\n\n"
        "Теперь капитаны должны зарегистрироваться:\n"
        "/captain A — капитан первой команды\n"
        "/captain B — капитан второй команды"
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

    action, team = TURNS[game["turn_index"]]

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
        await query.answer("Эта карта уже недоступна.", show_alert=True)
        return

    game["remaining"].remove(map_name)

    if action == "ban":
        game["bans"].append(map_name)
        game["turn_index"] += 1

        await query.edit_message_text(
            f"🚫 {team_name(game, team)} забанила {map_name}."
        )

        await show_turn(chat_id, context, game)
        return

    game["picks"][team] = map_name
    game["pending_map"] = map_name
    game["side_team"] = opposite(team)
    game["phase"] = "side"

    side_team = opposite(team)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("CT", callback_data="side:CT"),
            InlineKeyboardButton("T", callback_data="side:T"),
        ]
    ])

    await query.edit_message_text(
        f"🗺 {team_name(game, team)} выбрала {map_name}!\n\n"
        f"Теперь {team_name(game, side_team)} выбирает сторону:",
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


async def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("veto", veto))
    app.add_handler(CommandHandler("captain", captain))
    app.add_handler(CommandHandler("cancelveto", cancel_veto))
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
