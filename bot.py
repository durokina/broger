import asyncio
import logging
import random
import os
import aiosqlite
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode, DiceEmoji
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest

# ==================== НАСТРОЙКИ ====================
BOT_TOKEN = "9129826059:AAFj6s5EXYPEesFkZ04EMwoQs8_7jMBHeyM"
ADMIN_ID = 8356284598
DB_PATH = "mcity_bot.db"
PHONE = "+7 913 893 99 30"
COMMISSION = 5  # Наценка при пополнении (5%)
STAR_RATE = 1.8 # 1 звезда = 1.8 рубля
# ===================================================

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
router = Router()

class S(StatesGroup):
    promo = State()
    dep_amount = State()
    # Вывод на карту
    wd_amount = State()
    wd_phone = State()
    wd_bank = State()
    # Вывод в звездах
    wd_stars_amount = State()
    wd_stars_user = State()
    # Дуэли
    duel_bet = State()
    duel_username = State()
    # Админка
    admin_promo = State()
    admin_broadcast = State()
    admin_set_chance = State()
    # Игры
    dice_bet = State()
    roulette_bet = State()
    rocket_bet = State()
    upgrade_bet = State()
    upgrade_target = State()
    mines_bet = State()

class DB:
    def __init__(self, p): self.p = p

    async def init(self):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("""CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY, username TEXT, balance REAL DEFAULT 100.0,
                wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, ref_id INTEGER, banned INTEGER DEFAULT 0)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS promos (
                code TEXT PRIMARY KEY, reward REAL, activations_left INTEGER)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS promo_used (
                user_id INTEGER, code TEXT, PRIMARY KEY (user_id, code))""")
            await db.execute("""CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, type TEXT,
                amount REAL, details TEXT, status TEXT DEFAULT 'pending', created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS chances (
                game TEXT PRIMARY KEY, chance INTEGER DEFAULT 50)""")
            
            games = ["dice", "roulette", "rocket", "upgrade", "mines"]
            for g in games:
                await db.execute("INSERT OR IGNORE INTO chances (game, chance) VALUES (?, ?)", (g, 50))
            await db.commit()

    async def get_user(self, uid):
        async with aiosqlite.connect(self.p) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM users WHERE user_id=?", (uid,)) as c:
                return await c.fetchone()

    async def get_user_by_username(self, username):
        async with aiosqlite.connect(self.p) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM users WHERE username=?", (username,)) as c:
                return await c.fetchone()

    async def create_user(self, uid, name, ref=None):
        async with aiosqlite.connect(self.p) as db:
            async with db.execute("SELECT 1 FROM users WHERE user_id=?", (uid,)) as c:
                if await c.fetchone(): return
            await db.execute("INSERT INTO users (user_id,username,ref_id) VALUES (?,?,?)", (uid, name, ref))
            await db.commit()

    async def bal(self, uid, amt):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amt, uid))
            await db.commit()

    async def win(self, uid):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("UPDATE users SET wins=wins+1 WHERE user_id=?", (uid,))
            await db.commit()

    async def lose(self, uid):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("UPDATE users SET losses=losses+1 WHERE user_id=?", (uid,))
            await db.commit()

    async def add_req(self, uid, t, amt, details=""):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("INSERT INTO requests (user_id,type,amount,details) VALUES (?,?,?,?)", (uid, t, amt, details))
            await db.commit()
        async with aiosqlite.connect(self.p) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT id FROM requests WHERE user_id=? AND type=? ORDER BY id DESC LIMIT 1", (uid, t)) as c:
                r = await c.fetchone()
                return r['id'] if r else 0

    async def get_chance(self, game):
        async with aiosqlite.connect(self.p) as db:
            async with db.execute("SELECT chance FROM chances WHERE game=?", (game,)) as c:
                r = await c.fetchone()
                return int(r[0]) if r else 50

    async def set_chance(self, game, chance):
        async with aiosqlite.connect(self.p) as db:
            await db.execute("UPDATE chances SET chance=? WHERE game=?", (chance, game))
            await db.commit()

db = DB(DB_PATH)

# ---------- ХЕЛПЕРЫ ----------
async def safe_edit(msg: Message, text: str, kb=None):
    try:
        await msg.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass

async def notify_admin(text, kb=None):
    try: await bot.send_message(ADMIN_ID, text, reply_markup=kb)
    except: pass

def back_kb(t="menu_main"):
    b = InlineKeyboardBuilder()
    b.button(text="🔙 Назад", callback_data=t)
    return b.as_markup()

# ---------- КЛАВИАТУРЫ ----------
def main_kb():
    b = InlineKeyboardBuilder()
    b.button(text="⚔️ Игра 1 на 1", callback_data="duel_start")
    b.button(text="🎰 Одиночные игры", callback_data="menu_games")
    b.button(text="👥 Добавить в друзья", callback_data="ref_system")
    b.button(text="🎁 Ввести промокод", callback_data="menu_promo")
    b.button(text="💳 Пополнить", callback_data="menu_deposit")
    b.button(text="👤 Профиль", callback_data="menu_profile")
    b.button(text="🏆 Топ 5 балансов", callback_data="menu_top")
    b.button(text="⚪ Кнопки в чате → снизу", callback_data="menu_help")
    b.adjust(2)
    return b.as_markup()

def games_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🎲 Кубик", callback_data="game_dice")
    b.button(text="🎰 Рулетка", callback_data="game_roulette")
    b.button(text="🚀 Ракета", callback_data="game_rocket")
    b.button(text="💎 Апгрейд", callback_data="game_upgrade")
    b.button(text="💣 Мины", callback_data="game_mines")
    b.button(text="📦 Кейсы", callback_data="game_cases")
    b.button(text="🔙 Назад", callback_data="menu_main")
    b.adjust(2)
    return b.as_markup()

def cases_kb():
    b = InlineKeyboardBuilder()
    b.button(text="🥉 Бронза (50₽)", callback_data="case_bronze")
    b.button(text="🥈 Серебро (200₽)", callback_data="case_silver")
    b.button(text="🥇 Золото (1000₽)", callback_data="case_gold")
    b.button(text="🔙 Назад", callback_data="menu_games")
    b.adjust(1)
    return b.as_markup()

def wd_kb():
    b = InlineKeyboardBuilder()
    b.button(text="💳 На карту/телефон", callback_data="wd_card_start")
    b.button(text="⭐ Вывести в звездах", callback_data="wd_stars_start")
    b.button(text="🔙 Назад", callback_data="menu_main")
    b.adjust(1)
    return b.as_markup()

def mines_grid(opened):
    b = InlineKeyboardBuilder()
    for i in range(9):
        if i in opened: b.button(text="💎", callback_data="mine_skip")
        else: b.button(text="⬜", callback_data=f"mine_open_{i}")
    b.adjust(3)
    b.button(text="💰 Забрать", callback_data="mine_take")
    b.button(text="🔙 Выйти", callback_data="menu_games")
    return b.as_markup()

# ---------- СТАРТ И МЕНЮ ----------
@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    name = message.from_user.username or message.from_user.first_name or "Игрок"
    u = await db.get_user(uid)
    if not u:
        await db.create_user(uid, name)
        await db.bal(uid, 100.0)
        await message.answer(f"👋 Привет, {name}!\nБонус: <b>100₽</b>", reply_markup=main_kb())
    else:
        if u['banned']: await message.answer("⛔ Вы заблокированы."); return
        await message.answer("👋 С возвращением!", reply_markup=main_kb())

@router.callback_query(F.data == "menu_main")
async def cb_main(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(cb.message, "🏠 <b>Главное меню</b>\nВыберите действие:", main_kb())
    await cb.answer()

@router.callback_query(F.data == "menu_games")
async def cb_games(cb: CallbackQuery):
    await safe_edit(cb.message, "🎰 <b>Одиночные игры:</b>", games_kb())
    await cb.answer()

@router.callback_query(F.data == "menu_profile")
async def cb_prof(cb: CallbackQuery):
    u = await db.get_user(cb.from_user.id)
    txt = (f"👤 <b>Профиль {u['username']}</b>\n"
           f"Пользователь: @{u['username']}\n"
           f"Баланс: <b>{u['balance']:.2f} руб.</b>\n"
           f"Побед: {u['wins']} | Поражений: {u['losses']}")
    
    b = InlineKeyboardBuilder()
    b.button(text="👥 Реферальная система", callback_data="ref_system")
    b.button(text="💳 Вывод", callback_data="menu_withdraw")
    b.button(text="📜 Правила", callback_data="show_rules")
    b.button(text="🔙 Назад", callback_data="menu_main")
    b.adjust(2, 1, 1)
    
    await safe_edit(cb.message, txt, b.as_markup())
    await cb.answer()

@router.callback_query(F.data == "ref_system")
async def ref_sys(cb: CallbackQuery):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{cb.from_user.id}"
    txt = f"👥 <b>Реферальная система</b>\n\nПриглашайте друзей и получайте 50₽ за каждого!\n\nВаша ссылка:\n<code>{link}</code>"
    await safe_edit(cb.message, txt, back_kb("menu_profile"))
    await cb.answer()

@router.callback_query(F.data == "show_rules")
async def show_rules(cb: CallbackQuery):
    rules = "📜 <b>Пользовательское соглашение</b>\n\n1. Средства не возвращаются при проигрыше.\n2. Запрещено использовать баги.\n3. Админ не несет ответственности за маркет."
    await safe_edit(cb.message, rules, back_kb("menu_profile"))
    await cb.answer()

@router.callback_query(F.data == "menu_top")
async def cb_top(cb: CallbackQuery):
    async with aiosqlite.connect(DB_PATH) as dbc:
        dbc.row_factory = aiosqlite.Row
        async with dbc.execute("SELECT username,balance FROM users ORDER BY balance DESC LIMIT 5") as c:
            rows = await c.fetchall()
    txt = "🏆 <b>Топ 5 балансов:</b>\n\n"
    for i, r in enumerate(rows, 1): txt += f"{i}. {r['username']} — {r['balance']:.2f}₽\n"
    await safe_edit(cb.message, txt, back_kb())
    await cb.answer()

@router.callback_query(F.data == "menu_help")
async def cb_help(cb: CallbackQuery):
    txt = f"ℹ️ <b>Помощь</b>\n\nПополнение: {PHONE} (Озон, Сбер).\nВывод от 200₽."
    await safe_edit(cb.message, txt, back_kb())
    await cb.answer()

# ---------- ДУЭЛИ (1 НА 1) ----------
@router.callback_query(F.data == "duel_start")
async def duel_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(S.duel_bet)
    await safe_edit(cb.message, "⚔️ <b>Игра 1 на 1</b>\n\nВведите сумму ставки (мин. 10₽):", back_kb())
    await cb.answer()

@router.message(S.duel_bet)
async def duel_set_bet(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if amount < 10: raise ValueError
    except: await message.answer("❌ Введите число от 10₽"); return
    
    u = await db.get_user(message.from_user.id)
    if u['balance'] < amount:
        await message.answer("❌ Недостаточно средств.")
        await state.clear()
        return
        
    await state.update_data(duel_amount=amount)
    await state.set_state(S.duel_username)
    await message.answer("Введите @username друга, которому хотите отправить вызов (он должен быть зарегистрирован в боте):")

@router.message(S.duel_username)
async def duel_set_user(message: Message, state: FSMContext):
    target_username = message.text.replace("@", "").strip()
    creator_id = message.from_user.id
    creator_username = message.from_user.username
    
    if target_username.lower() == str(creator_username).lower():
        await message.answer("❌ Нельзя вызвать самого себя.")
        return
        
    opponent = await db.get_user_by_username(target_username)
    if not opponent:
        await message.answer("❌ Игрок с таким юзернеймом не найден (он должен зайти в бота).")
        return
        
    data = await state.get_data()
    amount = data['duel_amount']
    
    await db.bal(creator_id, -amount)
    
    b = InlineKeyboardBuilder()
    b.button(text="✅ Принять", callback_data=f"duel_accept_{creator_id}_{amount}")
    b.button(text="❌ Отклонить", callback_data=f"duel_decline_{creator_id}_{amount}")
    
    try:
        await bot.send_message(
            opponent['user_id'], 
            f"⚔️ <b>Вызов на дуэль!</b>\n\n"
            f"Игрок @{creator_username} вызывает вас на 1 на 1.\n"
            f"Ставка: <b>{amount:.2f}₽</b>\n\n"
            f"Принять вызов?", 
            reply_markup=b.as_markup()
        )
        await message.answer(f"✅ Вызов отправлен игроку @{target_username}.", reply_markup=back_kb())
    except Exception as e:
        await message.answer("❌ Не удалось отправить сообщение. Возможно, игрок заблокировал бота.")
        await db.bal(creator_id, amount)
        
    await state.clear()

@router.callback_query(F.data.startswith("duel_accept_"))
async def duel_accept(cb: CallbackQuery):
    parts = cb.data.split("_")
    creator_id = int(parts[2])
    amount = float(parts[3])
    opponent_id = cb.from_user.id
    
    if creator_id == opponent_id:
        await cb.answer("Нельзя играть с собой", show_alert=True); return
        
    u_creator = await db.get_user(creator_id)
    u_opponent = await db.get_user(opponent_id)
    
    if u_opponent['balance'] < amount:
        await cb.answer("❌ У вас недостаточно средств!", show_alert=True)
        return
        
    await db.bal(opponent_id, -amount)
    await cb.message.edit_text("⚔️ Дуэль началась! Бросаем кубики...")
    
    try:
        m1 = await bot.send_dice(creator_id, emoji=DiceEmoji.DICE)
    except:
        await cb.message.edit_text("❌ Создатель заблокировал бота. Дуэль отменена.")
        await db.bal(opponent_id, amount)
        await db.bal(creator_id, amount)
        return
        
    await asyncio.sleep(3)
    
    m2 = await cb.message.answer_dice(emoji=DiceEmoji.DICE)
    await asyncio.sleep(3)
    
    v1 = m1.dice.value
    v2 = m2.dice.value
    
    if v1 > v2:
        winner_id, winner_name = creator_id, u_creator['username']
        loser_id = opponent_id
    elif v1 < v2:
        winner_id, winner_name = opponent_id, u_opponent['username']
        loser_id = creator_id
    else:
        await db.bal(creator_id, amount)
        await db.bal(opponent_id, amount)
        await cb.message.answer(f"🤝 Ничья ({v1}:{v2})! Средства возвращены.")
        return
        
    prize = amount * 2
    await db.bal(winner_id, prize)
    await db.win(winner_id)
    await db.lose(loser_id)
    
    await cb.message.answer(
        f"🏆 <b>Победитель: @{winner_name}!</b>\n\n"
        f"Счет: {v1} : {v2}\n"
        f"Выигрыш: <b>{prize:.2f}₽</b>"
    )
    try:
        await bot.send_message(winner_id, f"🎉 Вы победили в дуэли! Выигрыш: {prize:.2f}₽")
        await bot.send_message(loser_id, f"😢 Вы проиграли дуэль. Потеряно: {amount:.2f}₽")
    except: pass

@router.callback_query(F.data.startswith("duel_decline_"))
async def duel_decline(cb: CallbackQuery):
    parts = cb.data.split("_")
    creator_id = int(parts[2])
    amount = float(parts[3])
    
    await db.bal(creator_id, amount) # Возвращаем ставку
    await cb.message.edit_text("❌ Вы отклонили вызов.")
    try:
        await bot.send_message(creator_id, f"❌ Игрок @{cb.from_user.username} отклонил вашу дуэль. Ставка возвращена.")
    except: pass
    await cb.answer()

# ---------- ПОПОЛНЕНИЕ ----------
@router.callback_query(F.data == "menu_deposit")
async def cb_dep(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(S.dep_amount)
    txt = "➕ <b>Пополнение</b>\n\nВведите сумму, на которую хотите пополнить баланс (мин. 10₽):"
    await safe_edit(cb.message, txt, back_kb())
    await cb.answer()

@router.message(S.dep_amount)
async def process_dep(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if amount < 10: raise ValueError
    except: await message.answer("❌ Введите число от 10₽"); return
    
    total = amount * 1.05
    await state.update_data(dep_amount=amount)
    
    txt = (f"💳 <b>К оплате: {total:.2f}₽</b> (включая 5% комиссию)\n\n"
           f"Переведите точную сумму на номер:\n"
           f"<code>{PHONE}</code>\n"
           f"Банк: <b>Озон Банк</b> или <b>Сбер</b>")
    
    b = InlineKeyboardBuilder()
    b.button(text="✅ Я перевел", callback_data="dep_paid")
    b.button(text="🔙 Отмена", callback_data="menu_main")
    b.adjust(1)
    
    await message.answer(txt, reply_markup=b.as_markup())

@router.callback_query(F.data == "dep_paid")
async def dep_paid(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    amount = data.get('dep_amount')
    if not amount: await cb.answer("Ошибка", show_alert=True); return
    
    total = amount * 1.05
    rid = await db.add_req(cb.from_user.id, "deposit", amount, f"К оплате: {total:.2f}₽")
    
    b = InlineKeyboardBuilder()
    b.button(text=f"✅ Одобрить #{rid}", callback_data=f"adm_ok_{rid}")
    b.button(text=f"❌ Отклонить #{rid}", callback_data=f"adm_no_{rid}")
    b.adjust(2)
    
    await notify_admin(f"💳 <b>Заявка на пополнение</b>\nID: <code>{cb.from_user.id}</code>\nЗачислено: <b>{amount}₽</b>\nК оплате: <b>{total:.2f}₽</b>", b.as_markup())
    await safe_edit(cb.message, f"✅ Заявка на <b>{amount}₽</b> создана. Ожидайте.", back_kb())
    await state.clear()
    await cb.answer()

# ---------- ВЫВОД ----------
@router.callback_query(F.data == "menu_withdraw")
async def cb_wd(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    u = await db.get_user(cb.from_user.id)
    txt = f"➖ <b>Вывод средств</b>\nБаланс: <b>{u['balance']:.2f}₽</b>\nМинимум: <b>200₽</b>"
    await safe_edit(cb.message, txt, wd_kb())
    await cb.answer()

@router.callback_query(F.data == "wd_card_start")
async def wd_card_start(cb: CallbackQuery, state: FSMContext):
    u = await db.get_user(cb.from_user.id)
    if u['balance'] < 200: await cb.answer("❌ Минимум 200₽", show_alert=True); return
    await state.set_state(S.wd_amount)
    await safe_edit(cb.message, "💳 Введите сумму вывода (мин. 200₽):", back_kb("menu_withdraw"))
    await cb.answer()

@router.message(S.wd_amount)
async def wd_amt(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if amount < 200: raise ValueError
    except: await message.answer("❌ Введите число от 200₽"); return
    
    u = await db.get_user(message.from_user.id)
    if u['balance'] < amount: await message.answer("❌ Недостаточно средств"); return
    
    await state.update_data(wd=amount)
    await state.set_state(S.wd_phone)
    await message.answer("📱 Введите номер телефона (например, +7 900 000 00 00):")

@router.message(S.wd_phone)
async def wd_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    if len(phone) < 10: await message.answer("❌ Некорректный номер"); return
    await state.update_data(phone=phone)
    await state.set_state(S.wd_bank)
    
    b = InlineKeyboardBuilder()
    b.button(text="🟢 Сбер", callback_data="wd_bank_Сбер")
    b.button(text="🔵 Озон", callback_data="wd_bank_Озон")
    b.button(text="🔙 Отмена", callback_data="menu_main")
    b.adjust(2, 1)
    await message.answer("🏦 Выберите банк:", reply_markup=b.as_markup())

@router.callback_query(F.data.startswith("wd_bank_"))
async def wd_bank(cb: CallbackQuery, state: FSMContext):
    bank = cb.data.split("_")[2]
    data = await state.get_data()
    amount = data['wd']
    phone = data['phone']
    
    await db.bal(cb.from_user.id, -amount)
    rid = await db.add_req(cb.from_user.id, "withdraw", amount, f"Карта: {bank}, Тел: {phone}")
    
    b = InlineKeyboardBuilder()
    b.button(text=f"✅ #{rid}", callback_data=f"adm_ok_{rid}")
    b.button(text=f"❌ #{rid}", callback_data=f"adm_no_{rid}")
    b.adjust(2)
    
    await notify_admin(f"➖ <b>Вывод (Карта)</b>\nID: <code>{cb.from_user.id}</code>\nСумма: <b>{amount:.2f}₽</b>\nБанк: <b>{bank}</b>\nТел: <code>{phone}</code>", b.as_markup())
    await safe_edit(cb.message, f"✅ Заявка на вывод <b>{amount:.2f}₽</b> создана.", back_kb())
    await state.clear()
    await cb.answer()

# --- ВЫВОД В ЗВЕЗДАХ ---
@router.callback_query(F.data == "wd_stars_start")
async def wd_stars_start(cb: CallbackQuery, state: FSMContext):
    u = await db.get_user(cb.from_user.id)
    if u['balance'] < 180: 
        await cb.answer(f"❌ Минимум 180₽ (100 звезд)", show_alert=True)
        return
    await state.set_state(S.wd_stars_amount)
    txt = f"⭐ <b>Вывод в Telegram Stars</b>\n\nКурс: 1 звезда = {STAR_RATE}₽\nВведите сумму в рублях (мин. 180₽):"
    await safe_edit(cb.message, txt, back_kb("menu_withdraw"))
    await cb.answer()

@router.message(S.wd_stars_amount)
async def wd_stars_amt(message: Message, state: FSMContext):
    try:
        amount_rub = float(message.text.replace(",", "."))
        if amount_rub < 180: raise ValueError
    except: await message.answer("❌ Введите число от 180₽"); return
    
    u = await db.get_user(message.from_user.id)
    if u['balance'] < amount_rub: await message.answer("❌ Недостаточно средств"); return
    
    stars = amount_rub / STAR_RATE
    await state.update_data(stars_rub=amount_rub, stars_amount=stars)
    await state.set_state(S.wd_stars_user)
    await message.answer(f"Вы получите <b>{stars:.1f} ⭐</b>.\n\nВведите ваш @username в Telegram для перевода:")

@router.message(S.wd_stars_user)
async def wd_stars_user(message: Message, state: FSMContext):
    username = message.text.replace("@", "").strip()
    if len(username) < 3: await message.answer("❌ Некорректный юзернейм"); return
    
    data = await state.get_data()
    rub = data['stars_rub']
    stars = data['stars_amount']
    
    await db.bal(message.from_user.id, -rub)
    rid = await db.add_req(message.from_user.id, "withdraw", rub, f"Звезды: {stars:.1f}⭐, Юзер: @{username}")
    
    b = InlineKeyboardBuilder()
    b.button(text=f"✅ #{rid}", callback_data=f"adm_ok_{rid}")
    b.button(text=f"❌ #{rid}", callback_data=f"adm_no_{rid}")
    b.adjust(2)
    
    await notify_admin(f"⭐ <b>Вывод в Stars</b>\nID: <code>{message.from_user.id}</code>\nСумма: <b>{rub:.2f}₽</b>\nЗвезды: <b>{stars:.1f} ⭐</b>\nЮзер: <code>@{username}</code>", b.as_markup())
    await message.answer(f"✅ Заявка на вывод <b>{stars:.1f} ⭐</b> создана.", reply_markup=back_kb())
    await state.clear()

# ---------- ИГРЫ (С РАБОЧИМИ ШАНСАМИ) ----------
@router.callback_query(F.data == "game_dice")
async def g_dice(cb: CallbackQuery, state: FSMContext):
    chance = await db.get_chance("dice")
    await state.set_state(S.dice_bet)
    await safe_edit(cb.message, f"🎲 Введите ставку (мин. 10₽):\n\nТекущий шанс выигрыша: <b>{chance}%</b>", back_kb("menu_games"))
    await cb.answer()

@router.message(S.dice_bet)
async def p_dice(message: Message, state: FSMContext):
    try: amount = float(message.text)
    except: await message.answer("❌ Введите число"); return
    if amount < 10: await message.answer("❌ Мин 10₽"); return
    u = await db.get_user(message.from_user.id)
    if not u or u['balance'] < amount: await message.answer("❌ Нет средств"); await state.clear(); return
    
    await db.bal(message.from_user.id, -amount)
    m = await message.answer_dice(emoji=DiceEmoji.DICE)
    await asyncio.sleep(3)
    
    chance = await db.get_chance("dice")
    if random.randint(1, 100) <= chance:
        w = amount * 2
        await db.bal(message.from_user.id, w); await db.win(message.from_user.id)
        await message.answer(f"🎉 Выпало {m.dice.value}! Выигрыш: <b>{w:.2f}₽</b>", reply_markup=back_kb("menu_games"))
    else:
        await db.lose(message.from_user.id)
        await message.answer(f"😢 Выпало {m.dice.value}. Проигрыш: <b>{amount:.2f}₽</b>", reply_markup=back_kb("menu_games"))
    await state.clear()

@router.callback_query(F.data == "game_rocket")
async def g_rocket(cb: CallbackQuery, state: FSMContext):
    chance = await db.get_chance("rocket")
    await state.set_state(S.rocket_bet)
    await safe_edit(cb.message, f"🚀 Введите ставку (мин. 10₽):\n\nШанс уцелеть (за шаг): <b>{chance}%</b>", back_kb("menu_games"))
    await cb.answer()

@router.message(S.rocket_bet)
async def p_rocket(message: Message, state: FSMContext):
    try: amount = float(message.text)
    except: await message.answer("❌ Введите число"); return
    if amount < 10: await message.answer("❌ Мин 10₽"); return
    u = await db.get_user(message.from_user.id)
    if not u or u['balance'] < amount: await message.answer("❌ Нет средств"); await state.clear(); return
    
    await db.bal(message.from_user.id, -amount)
    await state.update_data(amount=amount, mult=1.0, alive=True)
    
    b = InlineKeyboardBuilder()
    b.button(text="💰 ЗАБРАТЬ", callback_data="rocket_cashout")
    b.button(text="🔙 Назад", callback_data="menu_games")
    b.adjust(1)
    
    msg = await message.answer("🚀 Ракета взлетает!\n📈 Множитель: x1.0", reply_markup=b.as_markup())
    
    chance = await db.get_chance("rocket")
    while True:
        data = await state.get_data()
        if not data.get('alive'): break
        
        await asyncio.sleep(1.0)
        data = await state.get_data()
        if not data.get('alive'): break
        
        mult = data['mult'] + 0.2
        await state.update_data(mult=mult)
        
        if random.randint(1, 100) > chance:
            await state.update_data(alive=False)
            await db.lose(message.from_user.id)
            await safe_edit(msg, f"💥 Взрыв на x{mult:.1f}!\nПроигрыш: <b>{amount:.2f}₽</b>", back_kb("menu_games"))
            await state.clear()
            return
            
        await safe_edit(msg, f"🚀 Ракета летит!\n📈 Множитель: <b>x{mult:.1f}</b>\n💰 Потенциал: <b>{amount*mult:.2f}₽</b>", b.as_markup())

@router.callback_query(F.data == "rocket_cashout")
async def rocket_cashout(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if not data.get('alive'): await cb.answer("Уже взорвалась", show_alert=True); return
    
    mult = data['mult']
    amount = data['amount']
    w = amount * mult
    
    await state.update_data(alive=False)
    await db.bal(cb.from_user.id, w); await db.win(cb.from_user.id)
    await safe_edit(cb.message, f"💸 Вы забрали на <b>x{mult:.1f}</b>!\n💰 Выигрыш: <b>{w:.2f}₽</b>", back_kb("menu_games"))
    await state.clear()
    await cb.answer()

@router.callback_query(F.data == "game_upgrade")
async def g_up(cb: CallbackQuery, state: FSMContext):
    chance = await db.get_chance("upgrade")
    await state.set_state(S.upgrade_bet)
    await safe_edit(cb.message, f"💎 Введите ставку (мин. 10₽):\n\nБазовый шанс: <b>{chance}%</b> (делится на множитель)", back_kb("menu_games"))
    await cb.answer()

@router.message(S.upgrade_bet)
async def up_bet(message: Message, state: FSMContext):
    try: amount = float(message.text)
    except: await message.answer("❌ Введите число"); return
    if amount < 10: await message.answer("❌ Мин 10₽"); return
    u = await db.get_user(message.from_user.id)
    if not u or u['balance'] < amount: await message.answer("❌ Нет средств"); await state.clear(); return
    
    await state.update_data(bet=amount)
    await state.set_state(S.upgrade_target)
    
    b = InlineKeyboardBuilder()
    for mult in [1.5, 2.0, 3.0, 5.0, 10.0]:
        b.button(text=f"x{mult}", callback_data=f"up_target_{mult}")
    b.button(text="🔙 Отмена", callback_data="menu_games")
    b.adjust(2)
    await message.answer(f"💎 Ставка: {amount:.2f}₽\nВыберите множитель:", reply_markup=b.as_markup())

@router.callback_query(F.data.startswith("up_target_"))
async def up_play(cb: CallbackQuery, state: FSMContext):
    mult = float(cb.data.split("_")[2])
    data = await state.get_data()
    amount = data.get('bet')
    if not amount: await cb.answer("Ошибка", show_alert=True); return

    u = await db.get_user(cb.from_user.id)
    if u['balance'] < amount: await cb.answer("❌ Нет средств", show_alert=True); await state.clear(); return

    await db.bal(cb.from_user.id, -amount)
    msg = await cb.message.edit_text("💎 Улучшаем...")
    items = ["🥉", "🥈", "🥇", "💎", "👑"]
    
    for i in range(4):
        await asyncio.sleep(0.4)
        text = "💎 " + " → ".join(items[:i+2])
        await safe_edit(msg, text)
    
    chance = await db.get_chance("upgrade")
    real_chance = int(chance / mult) 
    
    if random.randint(1, 100) <= real_chance:
        w = amount * mult
        await db.bal(cb.from_user.id, w); await db.win(cb.from_user.id)
        await safe_edit(msg, f"✨ Успех! (Шанс был {real_chance}%)\nВыигрыш: <b>{w:.2f}₽</b>", back_kb("menu_games"))
    else:
        await db.lose(cb.from_user.id)
        await safe_edit(msg, f"💔 Провал! (Шанс был {real_chance}%)\nПроигрыш: <b>{amount:.2f}₽</b>", back_kb("menu_games"))
    await state.clear()
    await cb.answer()

@router.callback_query(F.data == "game_mines")
async def g_mines(cb: CallbackQuery, state: FSMContext):
    chance = await db.get_chance("mines")
    await state.set_state(S.mines_bet)
    await safe_edit(cb.message, f"💣 Введите ставку (мин. 10₽):\n\nШанс на мину (за клик): <b>{100-chance}%</b>", back_kb("menu_games"))
    await cb.answer()

@router.message(S.mines_bet)
async def p_mines_bet(message: Message, state: FSMContext):
    try: amount = float(message.text)
    except: await message.answer("❌ Введите число"); return
    if amount < 10: await message.answer("❌ Мин 10₽"); return
    u = await db.get_user(message.from_user.id)
    if not u or u['balance'] < amount: await message.answer("❌ Нет средств"); await state.clear(); return
    
    await db.bal(message.from_user.id, -amount)
    await state.update_data(mines=random.sample(range(9), 3), opened=[], amount=amount, mines_game=True)
    
    await message.answer(f"💣 <b>Мины</b>\nСтавка: {amount:.2f}₽", reply_markup=mines_grid([]))

@router.callback_query(F.data.startswith("mine_open_"))
async def mine_open(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if not data.get('mines_game'): await cb.answer("Игра не активна"); return
    
    idx = int(cb.data.split("_")[2])
    if idx in data['opened']: await cb.answer("Уже открыто"); return
    
    if idx in data['mines']:
        await db.lose(cb.from_user.id)
        b = InlineKeyboardBuilder()
        for i in range(9): b.button(text="💥" if i in data['mines'] else "💎", callback_data="mine_skip")
        b.adjust(3)
        b.button(text="🔙 В меню", callback_data="menu_games")
        await safe_edit(cb.message, f"💥 <b>Взрыв!</b>\nПроигрыш: <b>{data['amount']:.2f}₽</b>", b.as_markup())
        await state.clear(); await cb.answer(); return
        
    opened = data['opened'] + [idx]
    await state.update_data(opened=opened)
    
    if len(opened) >= 6:
        w = data['amount'] * 2
        await db.bal(cb.from_user.id, w); await db.win(cb.from_user.id)
        await safe_edit(cb.message, f"🎉 <b>Победа!</b>\nВыигрыш: <b>{w:.2f}₽</b>", back_kb("menu_games"))
        await state.clear(); await cb.answer(); return
        
    await safe_edit(cb.message, f"💣 <b>Мины</b>\nОткрыто: {len(opened)}/6\nПотенциал: <b>{data['amount']*(1+len(opened)*0.3):.2f}₽</b>", mines_grid(opened))
    await cb.answer()

@router.callback_query(F.data == "mine_take")
async def mine_take(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if not data.get('mines_game') or not data.get('opened'): await cb.answer("Откройте клетку", show_alert=True); return
    
    w = data['amount'] * (1 + len(data['opened']) * 0.3)
    await db.bal(cb.from_user.id, w); await db.win(cb.from_user.id)
    await safe_edit(cb.message, f"💰 Вы забрали: <b>{w:.2f}₽</b>", back_kb("menu_games"))
    await state.clear(); await cb.answer()

@router.callback_query(F.data == "mine_skip")
async def mine_skip(cb: CallbackQuery): await cb.answer("Уже открыто")

# ---------- КЕЙСЫ ----------
@router.callback_query(F.data == "game_cases")
async def cb_cases(cb: CallbackQuery):
    await safe_edit(cb.message, "📦 <b>Выберите кейс:</b>", cases_kb())
    await cb.answer()

@router.callback_query(F.data.startswith("case_"))
async def cb_case(cb: CallbackQuery):
    t = cb.data.split("_")[1]
    prices = {"bronze": 50, "silver": 200, "gold": 1000}
    price = prices[t]
    u = await db.get_user(cb.from_user.id)
    if u['balance'] < price: await cb.answer("❌ Нет средств", show_alert=True); return
    
    await db.bal(cb.from_user.id, -price)
    msg = await cb.message.edit_text("📦 Открываем...")
    for i in range(3):
        await asyncio.sleep(0.5)
        await safe_edit(msg, f"📦 Открываем{'.'*(i+1)}")
        
    if t=="bronze": reward = random.uniform(10,100)
    elif t=="silver": reward = random.uniform(50,500)
    else: reward = random.uniform(200,3000)
    
    reward = round(reward,2)
    await db.bal(cb.from_user.id, reward); await db.win(cb.from_user.id)
    await safe_edit(msg, f"🎉 Награда: <b>{reward:.2f}₽</b>!", back_kb("menu_games"))
    await cb.answer()

# ---------- ПРОМО ----------
@router.callback_query(F.data == "menu_promo")
async def cb_promo(cb: CallbackQuery, state: FSMContext):
    await state.set_state(S.promo)
    await safe_edit(cb.message, "🎁 Введите промокод:", back_kb())
    await cb.answer()

@router.message(S.promo)
async def process_promo(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    async with aiosqlite.connect(DB_PATH) as dbc:
        dbc.row_factory = aiosqlite.Row
        async with dbc.execute("SELECT * FROM promos WHERE code=?", (code,)) as c:
            p = await c.fetchone()
        if not p: await message.answer("❌ Не найден.", reply_markup=back_kb())
        elif p['activations_left'] <= 0: await message.answer("❌ Закончился.", reply_markup=back_kb())
        else:
            async with dbc.execute("SELECT 1 FROM promo_used WHERE user_id=? AND code=?", (message.from_user.id, code)) as c2:
                if await c2.fetchone(): await message.answer("❌ Вы уже использовали.", reply_markup=back_kb())
                else:
                    await dbc.execute("INSERT INTO promo_used (user_id,code) VALUES (?,?)", (message.from_user.id, code))
                    await dbc.execute("UPDATE promos SET activations_left=activations_left-1 WHERE code=?", (code,))
                    await dbc.commit()
                    await db.bal(message.from_user.id, p['reward'])
                    await message.answer(f"✅ Активирован! +<b>{p['reward']:.2f}₽</b>", reply_markup=back_kb())
    await state.clear()

# ---------- АДМИН ПАНЕЛЬ ----------
@router.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id != ADMIN_ID: return
    b = InlineKeyboardBuilder()
    b.button(text="📊 Статистика", callback_data="adm_stats")
    b.button(text="💳 Заявки", callback_data="adm_requests")
    b.button(text="🎁 Создать промо", callback_data="adm_promo")
    b.button(text="🎲 Шансы игр", callback_data="adm_chances")
    b.button(text="📢 Рассылка", callback_data="adm_broadcast")
    b.adjust(1)
    await message.answer("👑 <b>Админ-панель</b>", reply_markup=b.as_markup())

@router.callback_query(F.data == "adm_chances")
async def adm_chances(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return
    b = InlineKeyboardBuilder()
    games = ["dice", "roulette", "rocket", "upgrade", "mines"]
    for g in games:
        c = await db.get_chance(g)
        b.button(text=f"{g} ({c}%)", callback_data=f"adm_set_ch_{g}")
    b.button(text="🔙 Назад", callback_data="menu_main")
    b.adjust(1)
    await safe_edit(cb.message, "⚙️ <b>Настройка шансов</b>\nНажмите на игру, чтобы изменить шанс.", b.as_markup())
    await cb.answer()

@router.callback_query(F.data.startswith("adm_set_ch_"))
async def adm_set_ch(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id != ADMIN_ID: return
    game = cb.data.split("_")[3]
    await state.update_data(game=game)
    await state.set_state(S.admin_set_chance)
    await safe_edit(cb.message, f"Введите новый шанс для {game} (от 0 до 100):", back_kb("adm_chances"))
    await cb.answer()

@router.message(S.admin_set_chance)
async def adm_save_ch(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    try:
        ch = int(message.text)
        if not 0 <= ch <= 100: raise ValueError
    except: await message.answer("❌ Введите целое число от 0 до 100"); return
    
    data = await state.get_data()
    await db.set_chance(data['game'], ch)
    await message.answer(f"✅ Шанс для {data['game']} изменен на {ch}%", reply_markup=back_kb("adm_chances"))
    await state.clear()

@router.callback_query(F.data == "adm_requests")
async def adm_requests(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return
    async with aiosqlite.connect(DB_PATH) as dbc:
        dbc.row_factory = aiosqlite.Row
        async with dbc.execute("SELECT * FROM requests WHERE status='pending' LIMIT 5") as c:
            rows = await c.fetchall()
    if not rows: await cb.answer("Нет заявок", show_alert=True); return
    
    b = InlineKeyboardBuilder()
    text = "💳 <b>Заявки:</b>\n\n"
    for r in rows:
        text += f"#{r['id']} {r['type']} {r['amount']}₽ от {r['user_id']}\nДетали: {r['details']}\n\n"
        b.button(text=f"✅ #{r['id']}", callback_data=f"adm_ok_{r['id']}")
        b.button(text=f"❌ #{r['id']}", callback_data=f"adm_no_{r['id']}")
    b.button(text="🔙 Назад", callback_data="menu_main")
    b.adjust(2)
    await safe_edit(cb.message, text, b.as_markup())
    await cb.answer()

@router.callback_query(F.data.startswith("adm_ok_"))
async def adm_ok(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return
    rid = int(cb.data.split("_")[2])
    async with aiosqlite.connect(DB_PATH) as dbc:
        dbc.row_factory = aiosqlite.Row
        async with dbc.execute("SELECT * FROM requests WHERE id=? AND status='pending'", (rid,)) as c:
            r = await c.fetchone()
        if not r: await cb.answer("Уже обработано", show_alert=True); return
        await dbc.execute("UPDATE requests SET status='approved' WHERE id=?", (rid,))
        if r['type'] == "deposit":
            await dbc.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (r['amount'], r['user_id']))
        await dbc.commit()
    await cb.answer("Одобрено")
    try: await bot.send_message(r['user_id'], f"✅ Ваша заявка #{rid} одобрена!")
    except: pass
    await adm_requests(cb)

@router.callback_query(F.data.startswith("adm_no_"))
async def adm_no(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return
    rid = int(cb.data.split("_")[2])
    async with aiosqlite.connect(DB_PATH) as dbc:
        dbc.row_factory = aiosqlite.Row
        async with dbc.execute("SELECT * FROM requests WHERE id=? AND status='pending'", (rid,)) as c:
            r = await c.fetchone()
        if not r: await cb.answer("Уже обработано", show_alert=True); return
        await dbc.execute("UPDATE requests SET status='rejected' WHERE id=?", (rid,))
        if r['type'] == "withdraw":
            await dbc.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (r['amount'], r['user_id']))
        await dbc.commit()
    await cb.answer("Отклонено")
    try: await bot.send_message(r['user_id'], f"❌ Ваша заявка #{rid} отклонена. Средства возвращены.")
    except: pass
    await adm_requests(cb)

@router.callback_query(F.data == "adm_promo")
async def adm_promo(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id != ADMIN_ID: return
    await state.set_state(S.admin_promo)
    await safe_edit(cb.message, "Введите: КОД СУММА КОЛ-ВО\nПример: PROMO 100 5", back_kb())
    await cb.answer()

@router.message(S.admin_promo)
async def adm_promo_create(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    try:
        p = message.text.split()
        code, rew, act = p[0].upper(), float(p[1]), int(p[2])
        async with aiosqlite.connect(DB_PATH) as dbc:
            await dbc.execute("INSERT OR REPLACE INTO promos VALUES (?,?,?)", (code, rew, act))
            await dbc.commit()
        await message.answer(f"✅ {code} создан!", reply_markup=back_kb())
    except: await message.answer("❌ Ошибка формата", reply_markup=back_kb())
    await state.clear()

@router.callback_query(F.data == "adm_broadcast")
async def adm_bc(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id != ADMIN_ID: return
    await state.set_state(S.admin_broadcast)
    await safe_edit(cb.message, "Введите текст рассылки:", back_kb())
    await cb.answer()

@router.message(S.admin_broadcast)
async def adm_bc_send(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    async with aiosqlite.connect(DB_PATH) as dbc:
        async with dbc.execute("SELECT user_id FROM users") as c:
            users = await c.fetchall()
    cnt = 0
    for (uid,) in users:
        try: await bot.send_message(uid, message.text); cnt += 1; await asyncio.sleep(0.05)
        except: pass
    await message.answer(f"✅ Отправлено: {cnt}", reply_markup=back_kb())
    await state.clear()

@router.callback_query(F.data == "adm_stats")
async def adm_stats(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID: return
    async with aiosqlite.connect(DB_PATH) as dbc:
        async with dbc.execute("SELECT COUNT(*), SUM(balance) FROM users") as c:
            cnt, tot = await c.fetchone()
    await safe_edit(cb.message, f"📊 Пользователей: {cnt}\n💰 Баланс: {tot or 0:.2f}₽", back_kb())
    await cb.answer()

# ---------- ЗАПУСК ----------
async def main():
    await db.init()
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен")