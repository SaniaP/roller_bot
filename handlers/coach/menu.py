"""Хендлеры тренера: главный экран, отмена, добавление ученика, статистика."""

from aiogram import Router, F
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from models import User, Workout, WorkoutRegistration, STATUS_ACTIVE
from handlers.coach.helpers import get_coach_menu_for, get_coach_menu_for_tg

router = Router()


# ==========================================
# СИСТЕМНЫЕ КОМАНДЫ
# ==========================================


@router.message(F.text == "❌ Отмена")
async def cmd_cancel(message: Message, state: FSMContext, session: AsyncSession):
    await state.clear()
    await message.answer(
        "❌ Действие отменено. Возвращаю вас в главное меню.",
        reply_markup=await get_coach_menu_for_tg(session, message.from_user.id),
    )


# ==========================================
# ПЕРЕКЛЮЧЕНИЕ: МЕНЮ ТРЕНЕРА ↔ МЕНЮ СПОРТСМЕНА
# ==========================================


@router.message(F.text == "🤸 Меню спортсмена")
async def coach_to_athlete_menu(message: Message, session: AsyncSession):
    """Тренер переключается в интерфейс спортсмена (без изменения БД).
    Кнопка видна только при включенном athlete-mode."""
    user = (
        await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
    ).scalar_one_or_none()
    if not user or not user.is_athlete_mode:
        await message.answer("⛔ Режим спортсмена для вас не включен.")
        return
    from keyboards.skater_kb import get_student_main_menu

    # Динамическая кнопка тренировки: если есть незавершенная личная — «Продолжить»
    has_active_workout = (
        await session.execute(
            select(Workout.id)
            .join(
                WorkoutRegistration,
                WorkoutRegistration.workout_id == Workout.id,
            )
            .where(
                WorkoutRegistration.student_id == user.id,
                Workout.status == STATUS_ACTIVE,
                Workout.is_solo.is_(True),
            )
            .limit(1)
        )
    ).scalar_one_or_none() is not None

    await message.answer(
        "🤸 <b>Режим спортсмена</b>\n\n"
        "Ваши результаты попадают в рейтинг по клубу и в общий рейтинг ",
        reply_markup=get_student_main_menu(
            is_solo=True,
            is_coach=True,
            has_active_workout=has_active_workout,
        ),
        parse_mode="HTML",
    )


@router.message(F.text == "👨‍🏫 Меню тренера")
async def athlete_to_coach_menu(message: Message, session: AsyncSession):
    """Тренер-спортсмен возвращается из интерфейса спортсмена в меню тренера
    (без изменения БД). Обычный студент сюда попасть не может: кнопка
    в клавиатуре не показывается, а хендлер проверяет и роль, и athlete-mode."""
    user = (
        await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
    ).scalar_one_or_none()
    if not user or not user.is_athlete_mode:
        await message.answer("⛔ Меню тренера доступно только тренерам.")
        return
    await message.answer(
        "👨‍🏫 <b>Меню тренера</b>",
        reply_markup=await get_coach_menu_for(session, user.id),
        parse_mode="HTML",
    )
