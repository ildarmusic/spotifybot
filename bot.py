import os
import asyncio
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from dotenv import load_dotenv
from db import DB

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
ADMIN_IDS = set(int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip())

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is empty")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is empty")
if not ADMIN_IDS:
    raise RuntimeError("ADMIN_IDS is empty (example: 12345,67890)")

class Reg(StatesGroup):
    waiting_name = State()

db = DB(DATABASE_URL)

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

def pay_keyboard(broadcast_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="Перевёл ✅", callback_data=f"paid:{broadcast_id}")
    return kb.as_markup()

def format_report(broadcast_id: int, rows) -> str:
    lines = [f"📣 Рассылка #{broadcast_id}", ""]
    for r in rows:
        username = r["username"]
        fullname = r["fullname"]
        delivered = r["delivered"]
        paid = r["paid"]
        error_text = r["error_text"]
        name = fullname + (f" (@{username})" if username else "")

        if not delivered:
            status = f"❌ не доставлено ({(error_text or 'ошибка')[:60]})"
        else:
            status = "✅" if paid else "⏳"

        lines.append(f"{status} — {name}")

    lines.append("")
    lines.append("Легенда: ⏳ ждём перевод / ✅ перевёл / ❌ не доставлено")
    return "\n".join(lines)

@dp.message(Command("myid"))
async def myid(message: Message):
    await message.answer(f"Твой ID: {message.from_user.id}")

@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.set_state(Reg.waiting_name)
    await message.answer("Привет! Напиши имя (например: Мурад).")

@dp.message(Reg.waiting_name)
async def got_name(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if len(name) < 2:
        return await message.answer("Напиши нормальное имя, пожалуйста.")
    if len(name) > 40:
        return await message.answer("Имя слишком длинное. Напиши короче, пожалуйста.")

    await db.upsert_subscriber(
        user_id=message.from_user.id,
        username=message.from_user.username,
        fullname=name
    )

    # уведомляем админов о новом подписчике
    username = message.from_user.username
    user_id = message.from_user.id
    mention = f"@{username}" if username else "без username"

    admin_text = (
        "🆕 Новый подпимчик\n"
        f"Имя: {name}\n"
        f"Username: {mention}\n"
        f"ID: {user_id}"
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(chat_id=admin_id, text=admin_text)
        except Exception:
            pass

    await state.clear()

    await message.answer(
        "Отлично, записал ✅\n"
        "Ну всё, кайфуй. Когда понадобятся твои бабки — сюда придёт уведомление 💸"
    )
@dp.message(Command("broadcast"))
async def broadcast(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("Нет доступа.")

    text = message.text.partition(" ")[2].strip()
    if not text:
        return await message.answer("Использование: /broadcast текст напоминания")

    temp = await message.answer("📨 Начинаю рассылку...")
    broadcast_id = await db.create_broadcast(text=text, admin_chat_id=temp.chat.id, admin_message_id=temp.message_id)

    subs = await db.get_subscribers()

    for s in subs:
        user_id = int(s["user_id"])
        try:
            await bot.send_message(user_id, text, reply_markup=pay_keyboard(broadcast_id))
            await db.set_delivery(broadcast_id, user_id, True, None)
        except Exception as e:
            err = str(e)
            await db.set_delivery(broadcast_id, user_id, False, err)
            if "blocked" in err.lower():
                await db.set_inactive(user_id)

        await asyncio.sleep(0.03)

    rows = await db.get_report_rows(broadcast_id)
    report = format_report(broadcast_id, rows)
    await bot.edit_message_text(chat_id=temp.chat.id, message_id=temp.message_id, text=report)

@dp.callback_query(F.data.startswith("paid:"))
async def paid(cb: CallbackQuery):
    broadcast_id = int(cb.data.split(":")[1])
    user_id = cb.from_user.id

    # 1️⃣ отмечаем оплату в базе
    await db.mark_paid(broadcast_id, user_id)

    # 2️⃣ удаляем сообщение с кнопкой у пользователя
    try:
        await cb.message.delete()
    except Exception:
        pass  # если вдруг нельзя удалить — не критично

    # 3️⃣ отправляем новое сообщение пользователю
    await bot.send_message(
        chat_id=user_id,
        text="Легенда, обнял 💛"
    )

    # 4️⃣ короткий callback-ответ (чтобы Telegram не крутил лоадер)
    await cb.answer()

    # 5️⃣ обновляем отчёт у админа
    admin_ref = await db.get_admin_ref(broadcast_id)
    if not admin_ref:
        return

    admin_chat_id, admin_message_id = admin_ref
    rows = await db.get_report_rows(broadcast_id)
    report = format_report(broadcast_id, rows)

    try:
        await bot.edit_message_text(
            chat_id=admin_chat_id,
            message_id=admin_message_id,
            text=report
        )
    except Exception:
        pass

async def main():
    await db.connect()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
