import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from config import BOT_TOKEN as TOKEN
# Подключаем нашего созданного охранника из папки middlewares
from middlewares.db_middleware import DbSessionMiddleware  

# ИМПОРТИРУЕМ НАШ РОУТЕР и роутер тренера
from handlers.common import router as common_router  
from handlers.coach import router as coach_router
from handlers.student import router as student_router
from handlers.profile import router as profile_router

# Добавили импорт движка и базы моделей
from database import engine, Base 

async def main():
    # Настраиваем логирование в консоль
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        stream=sys.stdout
    )
    #sys.stdout.reconfigure(encoding="utf-8", errors="replace") убрать?


    #  СИНХРОНИЗАЦИЯ СТРУКТУРЫ БД 
    # Проверяем, появились ли в models.py новые таблицы. 
    # Если появились — бот аккуратно достроит их, не трогая старые данные.
    print("⏳ Синхронизация структуры базы данных (актуализация таблиц)...")
    async with engine.begin() as conn:
        # Эта команда посмотрит на все модели из models.py и создаст таблицы, если их нет
        await conn.run_sync(Base.metadata.create_all)

        # Легкая миграция: SQLite не достраивает колонки существующих таблиц через create_all,
        # поэтому новые колонки моделей (например, trick_logs.needs_review) добавляем вручную
        import sqlite3
        from sqlalchemy import Boolean, Date, DateTime, Float, Integer, BigInteger, String, Text
        from models import TrickLog, User, WorkoutRegistration, Trick

        db_path = str(engine.url).split("///")[-1]
        sync_conn = sqlite3.connect(db_path)

        def sqlite_column_type(column):
            col_type = column.type
            if isinstance(col_type, (Text, String)):
                return "TEXT"
            if isinstance(col_type, (Integer, BigInteger, Boolean)):
                return "INTEGER"
            if isinstance(col_type, Float):
                return "REAL"
            if isinstance(col_type, (Date, DateTime)):
                return "TEXT"
            return "TEXT"

        def add_missing_columns(table_name, model):
            existing = {
                row[1] for row in sync_conn.execute(f"PRAGMA table_info({table_name})")
            }
            if not existing:
                return
            for column in model.__table__.columns:
                if column.name in existing:
                    continue
                sql_type = sqlite_column_type(column)
                default_sql = ""
                if table_name == "tricks" and column.name == "variation_count":
                    default_sql = " DEFAULT 1"
                elif column.nullable and sql_type != "TEXT":
                    default_sql = " DEFAULT NULL"
                elif table_name == "trick_logs":
                    default_sql = " DEFAULT 0"
                elif table_name == "workout_registrations" and column.name == "caused_level_up":
                    default_sql = " DEFAULT 0"
                sync_conn.execute(
                    f"ALTER TABLE {table_name} ADD COLUMN {column.name} {sql_type}{default_sql}"
                )
                print(f"   ➕ Добавлена колонка {table_name}.{column.name}")

        add_missing_columns("users", User)
        add_missing_columns("trick_logs", TrickLog)
        add_missing_columns("workout_registrations", WorkoutRegistration)
        add_missing_columns("tricks", Trick)

        sync_conn.commit()
        sync_conn.close()
    print("✅ Структура базы данных успешно синхронизирована!")


    # Инициализируем бот с поддержкой HTML-разметки в сообщениях
    bot = Bot(
        token=TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
    
    # Хранилище состояний в оперативной памяти (блокнот памяти FSM)
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)

    # ВАЖНО: Нанимаем охранника! Теперь база данных автоматически едет в хэндлеры
    # для сообщений и  инлайн-кнопок 
    dp.message.middleware(DbSessionMiddleware())

    dp.callback_query.middleware(DbSessionMiddleware())

    # РЕГИСТРИРУЕМ РОУТЕР
    # Передаем диспетчеру списки хэндлеров, чтобы он знал, как реагировать 
    # на команды, сообщения и кнопки пользователей.

  
    dp.include_router(coach_router)
    dp.include_router(student_router)
    dp.include_router(common_router)
    dp.include_router(profile_router)
    # Сообщение в консоль о старте
    print("🚀 Бот роллер-школы успешно запущен и готов к работе!")

    # Запуск бота (пропускаем накопленные апдейты при выключенном состоянии)
    # Меню команд в синей кнопке Telegram
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Главное меню и личный кабинет"),
            BotCommand(command="help", description="Помощь, контакты и подключение школ"),
        ]
    )
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Бот остановлен!")