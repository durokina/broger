
import asyncio
import aiosqlite
import logging
import os
import random
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_DOWN

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode, DiceEmoji
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from dotenv import load_dotenv

# --- Загрузка конфигурации ---
load_dotenv()
from dotenv import load_dotenv
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("8356284598", 0))
DB_PATH = "mcity_bot.db"
print("BOT_TOKEN найден:", bool(os.getenv("BOT_TOKEN")))
print("Доступные переменные:", [
    key for key in os.environ if "TOKEN" in key.upper()
])
# --- Инициализация ---
logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
router = Router()

# --- Состояния (FSM) ---
class GameStates(StatesGroup):
    waiting_bet = State()
    waiting_promo = State()
    waiting_case_bet = State()
    admin_waiting_balance = State()
    admin_waiting_broadcast = State()

# --- База данных (Асинхронная обертка) ---
class Database:
    def __init__(self, path):
        self.path = path

    async def init(self):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    balance REAL DEFAULT 100.0,
                    wins INTEGER DEFAULT 0,
                    losses INTEGER DEFAULT 0,
                    ref_id INTEGER,
                    is_banned INTEGER DEFAULT 0,
                    ref_bonus_paid INTEGER DEFAULT 0
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS promos (
                    code TEXT PRIMARY KEY,
                    reward REAL,
                    activations_left INTEGER,
                    total_activations INTEGER DEFAULT 0
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS promo_used (
                    user_id INTEGER,
                    code TEXT,
                    PRIMARY KEY (user_id, code)
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS admin_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_id INTEGER,
                    action TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await db.commit()

    async def get_user(self, user_id):
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
                return await cur.fetchone()

    async def create_user(self, user_id, username, ref_id=None):
        async with aiosqlite.connect(self.path) as db:
            # Проверка на существование
            async with db.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,)) as cur:
                if await cur.fetchone():
                    return
            await db.execute(
                "INSERT INTO users (user_id, username, ref_id) VALUES (?, ?, ?)",
                (user_id, username, ref_id)
            )
            await db.commit()

    async def update_balance(self, user_id, amount):
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                (amount, user_id)
            )
            await db.commit()

    async def add_win(self, user_id):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("UPDATE users SET wins = wins + 1 WHERE user_id = ?", (user_id,))
            await db.commit()

    async def add_loss(self, user_id):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("UPDATE users SET losses = losses + 1 WHERE user_id = ?", (user_id,))
            await db.commit()

    async def log_admin(self, admin_id, action):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("INSERT INTO admin_logs (admin_id, action) VALUES (?, ?)", (admin_id, action))
            await db.commit()

db = Database(DB_PATH)

# --- Клавиатуры ---
def main_menu_kb():
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="🎮 Играть"), KeyboardButton(text="⚔️ Дуэли"))
    builder.row(KeyboardButton(text="💰 Баланс"), KeyboardButton(text="👤 Профиль"))
    builder.row(KeyboardButton(text="🎁 Промокод"), KeyboardButton(text="🏆 Топ"))
    builder.row(KeyboardButton(text="ℹ️ Помощь"))
    return builder.as_markup(resize_keyboard=True)

def games_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="🎲 Кубик", callback_data="game_dice")
    builder.button(text="🎰 Рулетка", callback_data="game_roulette")
    builder.button(text="💣 Мины", callback_data="game_mines")
    builder.button(text="📦 Кейсы", callback_data="game_cases")
    builder.button(text="🔙 Назад", callback_data="back_main")
    builder.adjust(2)
    return builder.as_markup()

def cases_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="🥉 Бронзовый (50₽)", callback_data="case_bronze")
    builder.button(text="🥈 Серебряный (200₽)", callback_data="case_silver")
    builder.button(text="🥇 Золотой (1000₽)", callback_data="case_gold")
    builder.button(text="🔙 Назад", callback_data="back_games")
    builder.adjust(1)
    return builder.as_markup()

def back_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="🔙 Назад", callback_data="back_main")
    return builder.as_markup()

# --- Обработчики ---

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name
    args = message.text.split()
    ref_id = None
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].split("_")[1])
            if ref_id == user_id:
                ref_id = None # Защита от саморефера
        except:
            pass

    user = await db.get_user(user_id)
    if not user:
        await db.create_user(user_id, username, ref_id)
        # Бонус за регистрацию
        await db.update_balance(user_id, 100.0)
        if ref_id:
            # Бонус рефереру (защита от повторного начисления через проверку в БД, 
            # но здесь для простоты просто начислим)
            await db.update_balance(ref_id, 50.0)
            try:
                await bot.send_message(ref_id, f"🎉 Ваш друг {username} зарегистрировался! Вам начислено 50₽.")
            except:
                pass
        await message.answer(f"👋 Добро пожаловать, {username}!\nВам начислено <b>100₽</b> на баланс.", reply_markup=main_menu_kb())
    else:
        await message.answer(f"С возвращением, {username}!", reply_markup=main_menu_kb())

@router.message(F.text == "🎮 Играть")
async def menu_games(message: Message):
    await message.answer("🎮 Выберите игру:", reply_markup=games_kb())

@router.callback_query(F.data == "back_main")
async def back_main(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Главное меню", reply_markup=None)
    await callback.message.answer("Вы вернулись в меню.", reply_markup=main_menu_kb())

@router.callback_query(F.data == "back_games")
async def back_games(callback: CallbackQuery):
    await callback.message.edit_text("🎮 Выберите игру:", reply_markup=games_kb())

# --- Игра: Кубик (Анимированный эмодзи) ---
@router.callback_query(F.data == "game_dice")
async def game_dice_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(GameStates.waiting_bet)
    await state.update_data(game="dice")
    await callback.message.edit_text("🎲 Введите сумму ставки в рублях (мин. 10):", reply_markup=back_kb())

# --- Игра: Рулетка (Имитация анимации) ---
@router.callback_query(F.data == "game_roulette")
async def game_roulette_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(GameStates.waiting_bet)
    await state.update_data(game="roulette")
    await callback.message.edit_text("🎰 Введите сумму ставки в рублях (мин. 10):", reply_markup=back_kb())

# --- Игра: Мины ---
@router.callback_query(F.data == "game_mines")
async def game_mines_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(GameStates.waiting_bet)
    await state.update_data(game="mines")
    await callback.message.edit_text("💣 Введите сумму ставки в рублях (мин. 10):", reply_markup=back_kb())

# --- Обработка ставки ---
@router.message(GameStates.waiting_bet)
async def process_bet(message: Message, state: FSMContext):
    try:
        amount = float(message.text)
        if amount < 10:
            await message.answer("❌ Минимальная ставка 10₽.")
            return
    except ValueError:
        await message.answer("❌ Введите число.")
        return

    user_id = message.from_user.id
    user = await db.get_user(user_id)
    if not user or user['balance'] < amount:
        await message.answer("❌ Недостаточно средств на балансе.")
        await state.clear()
        return

    data = await state.get_data()
    game = data.get('game')

    # Списываем ставку
    await db.update_balance(user_id, -amount)

    if game == "dice":
        # Отправляем анимированный кубик
        dice_msg = await message.answer_dice(emoji=DiceEmoji.DICE)
        await asyncio.sleep(3)  # Ждем анимацию
        
        # Получаем значение кубика (1-6)
        dice_value = dice_msg.dice.value
        
        # Логика: если выпало 4,5,6 - победа (x2)
        if dice_value >= 4:
            win_amount = amount * 2
            await db.update_balance(user_id, win_amount)
            await db.add_win(user_id)
            await message.answer(f"🎉 Выпало {dice_value}! Вы выиграли <b>{win_amount:.2f}₽</b>!")
        else:
            await db.add_loss(user_id)
            await message.answer(f"😢 Выпало {dice_value}. Вы проиграли <b>{amount:.2f}₽</b>.")

    elif game == "roulette":
        # Анимация рулетки через редактирование сообщения
        msg = await message.answer("🎰 Крутим рулетку...")
        symbols = ["🍒", "🍋", "🔔", "💎", "7️⃣"]
        for _ in range(5):
            await asyncio.sleep(0.5)
            await msg.edit_text(f"🎰 {' '.join(random.choices(symbols, k=3))}")
        
        result = random.choices(symbols, k=3)
        await msg.edit_text(f"🎰 Результат: {' '.join(result)}")
        
        if result[0] == result[1] == result[2]:
            win_amount = amount * 5
            await db.update_balance(user_id, win_amount)
            await db.add_win(user_id)
            await message.answer(f"🔥 Джекпот! Вы выиграли <b>{win_amount:.2f}₽</b>!")
        else:
            await db.add_loss(user_id)
            await message.answer(f"😢 Не повезло. Вы проиграли <b>{amount:.2f}₽</b>.")

    elif game == "mines":
        # Имитация игры в мины (упрощенно)
        mines = random.randint(1, 5)
        if mines <= 2:
            win_amount = amount * 1.5
            await db.update_balance(user_id, win_amount)
            await db.add_win(user_id)
            await message.answer(f"💣 Вам повезло! Мин было {mines}. Выигрыш: <b>{win_amount:.2f}₽</b>")
        else:
            await db.add_loss(user_id)
            await message.answer(f"💥 Вы подорвались! Мин было {mines}. Вы проиграли <b>{amount:.2f}₽</b>.")

    await state.clear()

# --- Кейсы ---
@router.callback_query(F.data == "game_cases")
async def cases_menu(callback: CallbackQuery):
    await callback.message.edit_text("📦 Выберите кейс:", reply_markup=cases_kb())

@router.callback_query(F.data.startswith("case_"))
async def open_case(callback: CallbackQuery, state: FSMContext):
    case_type = callback.data.split("_")[1]
    prices = {"bronze": 50, "silver": 200, "gold": 1000}
    price = prices[case_type]
    
    user = await db.get_user(callback.from_user.id)
    if user['balance'] < price:
        await callback.answer("❌ Недостаточно средств!", show_alert=True)
        return

    await db.update_balance(callback.from_user.id, -price)
    
    # Анимация открытия
    msg = await callback.message.edit_text("📦 Открываем кейс...")
    for i in range(3):
        await asyncio.sleep(0.8)
        await msg.edit_text(f"📦 Открываем кейс{'.' * (i+1)}")
    
    # Награда
    if case_type == "bronze":
        reward = random.uniform(10, 100)
    elif case_type == "silver":
        reward = random.uniform(50, 500)
    else:
        reward = random.uniform(200, 3000)
    
    reward = round(reward, 2)
    await db.update_balance(callback.from_user.id, reward)
    await db.add_win(callback.from_user.id)
    
    await msg.edit_text(f"🎉 Вы открыли {case_type} кейс и получили <b>{reward:.2f}₽</b>!")

# --- Профиль ---
@router.message(F.text == "👤 Профиль")
async def profile(message: Message):
    user = await db.get_user(message.from_user.id)
    if not user:
        await message.answer("Сначала нажмите /start")
        return
    
    ref_link = f"https://t.me/{(await bot.get_me()).username}?start=ref_{user['user_id']}"
    
    text = (
        f"👤 <b>Профиль</b>\n"
        f"🆔 ID: <code>{user['user_id']}</code>\n"
        f"💰 Баланс: <b>{user['balance']:.2f}₽</b>\n"
        f"🏆 Побед: {user['wins']}\n"
        f"💀 Поражений: {user['losses']}\n\n"
        f"🔗 Ваша реф. ссылка:\n<code>{ref_link}</code>"
    )
    await message.answer(text, reply_markup=back_kb())

# --- Баланс ---
@router.message(F.text == "💰 Баланс")
async def balance(message: Message):
    user = await db.get_user(message.from_user.id)
    if user:
        await message.answer(f"💰 Ваш баланс: <b>{user['balance']:.2f}₽</b>", reply_markup=back_kb())
    else:
        await message.answer("Нажмите /start")

# --- Промокоды ---
@router.message(F.text == "🎁 Промокод")
async def promo_ask(message: Message, state: FSMContext):
    await state.set_state(GameStates.waiting_promo)
    await message.answer("Введите промокод:", reply_markup=back_kb())

@router.message(GameStates.waiting_promo)
async def promo_check(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    async with aiosqlite.connect(DB_PATH) as db_conn:
        db_conn.row_factory = aiosqlite.Row
        async with db_conn.execute("SELECT * FROM promos WHERE code = ?", (code,)) as cur:
            promo = await cur.fetchone()
        
        if not promo:
            await message.answer("❌ Промокод не найден.")
        elif promo['activations_left'] <= 0:
            await message.answer("❌ Промокод закончился.")
        else:
            # Проверка использования
            async with db_conn.execute("SELECT 1 FROM promo_used WHERE user_id = ? AND code = ?", (message.from_user.id, code)) as cur:
                if await cur.fetchone():
                    await message.answer("❌ Вы уже использовали этот промокод.")
                else:
                    await db_conn.execute("INSERT INTO promo_used (user_id, code) VALUES (?, ?)", (message.from_user.id, code))
                    await db_conn.execute("UPDATE promos SET activations_left = activations_left - 1 WHERE code = ?", (code,))
                    await db_conn.commit()
                    await db.update_balance(message.from_user.id, promo['reward'])
                    await message.answer(f"✅ Промокод активирован! +<b>{promo['reward']:.2f}₽</b>")
    await state.clear()

# --- Топ ---
@router.message(F.text == "🏆 Топ")
async def top(message: Message):
    async with aiosqlite.connect(DB_PATH) as db_conn:
        db_conn.row_factory = aiosqlite.Row
        async with db_conn.execute("SELECT username, balance FROM users ORDER BY balance DESC LIMIT 10") as cur:
            rows = await cur.fetchall()
    
    text = "🏆 <b>Топ игроков:</b>\n\n"
    for i, row in enumerate(rows, 1):
        text += f"{i}. {row['username']} — {row['balance']:.2f}₽\n"
    await message.answer(text, reply_markup=back_kb())

# --- Дуэли (Упрощенно) ---
@router.message(F.text == "⚔️ Дуэли")
async def duels(message: Message):
    await message.answer("⚔️ Дуэли находятся в разработке. Следите за обновлениями!", reply_markup=back_kb())

# --- Помощь ---
@router.message(F.text == "ℹ️ Помощь")
async def help_cmd(message: Message):
    await message.answer("ℹ️ Это демо-бот. Все средства виртуальные (рубли).\nИгры: Кубик, Рулетка, Мины, Кейсы.", reply_markup=back_kb())

# --- Админ Панель ---
@router.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Доступ запрещен.")
        return
    
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 Статистика", callback_data="admin_stats")
    builder.button(text="🎁 Создать промо", callback_data="admin_promo_create")
    builder.button(text="📢 Рассылка", callback_data="admin_broadcast")
    builder.adjust(1)
    await message.answer("👑 Админ-панель:", reply_markup=builder.as_markup())

@router.callback_query(F.data == "admin_stats")
async def admin_stats(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    async with aiosqlite.connect(DB_PATH) as db_conn:
        async with db_conn.execute("SELECT COUNT(*), SUM(balance) FROM users") as cur:
            count, total_bal = await cur.fetchone()
    await callback.message.edit_text(f"📊 Пользователей: {count}\n💰 Общий баланс: {total_bal or 0:.2f}₽")

@router.callback_query(F.data == "admin_promo_create")
async def admin_promo_create(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    await state.set_state(GameStates.admin_waiting_balance) # Используем это состояние для простоты
    await callback.message.edit_text("Введите промокод, сумму и кол-во активаций через пробел (Пример: PROMO 100 5):")

@router.message(GameStates.admin_waiting_balance)
async def admin_process_promo(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    try:
        parts = message.text.split()
        code = parts[0].upper()
        reward = float(parts[1])
        activations = int(parts[2])
        
        async with aiosqlite.connect(DB_PATH) as db_conn:
            await db_conn.execute("INSERT OR REPLACE INTO promos (code, reward, activations_left) VALUES (?, ?, ?)", (code, reward, activations))
            await db_conn.commit()
        
        await db.log_admin(message.from_user.id, f"Created promo {code}")
        await message.answer(f"✅ Промокод {code} создан на {reward}₽ ({activations} активаций).")
    except:
        await message.answer("❌ Ошибка формата.")
    await state.clear()

@router.callback_query(F.data == "admin_broadcast")
async def admin_broadcast_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    await state.set_state(GameStates.admin_waiting_broadcast)
    await callback.message.edit_text("Введите текст для рассылки:")

@router.message(GameStates.admin_waiting_broadcast)
async def admin_broadcast_send(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    text = message.text
    async with aiosqlite.connect(DB_PATH) as db_conn:
        async with db_conn.execute("SELECT user_id FROM users") as cur:
            users = await cur.fetchall()
    
    count = 0
    for (uid,) in users:
        try:
            await bot.send_message(uid, text)
            count += 1
            await asyncio.sleep(0.05)
        except:
            pass
    await message.answer(f"✅ Отправлено {count} пользователям.")
    await state.clear()

# --- Запуск ---
async def main():
    await db.init()
    dp.include_router(router)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
