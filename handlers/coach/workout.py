"""Логика тренировки: старт/продолжение, добавление спортсменов, карточка, финализация..."""

import json
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from models import (
    User,
    Workout,
    WorkoutRegistration,
    TrickLog,
    STATUS_ACTIVE,
    STATUS_CLOSED,
    CoachStudent,
)
from states.workout_states import CoachWorkoutStates
from keyboards.coach_kb import (
    get_active_workout_kb,
    WorkoutAction,
)
from calculator import calculate_workout_result, check_level_up
from handlers.coach.helpers import (
    get_coach_menu_for,
    get_coach_menu_for_tg,
    get_workout_students,
    new_workout_now,
    show_skater_card_or_main_list,
)
from keyboards.skater_kb import get_student_main_menu, student_menu_for

router = Router()


@router.message(F.text.in_({"🏋️ Начать тренировку", "🏋️ Продолжить тренировку"}))
async def coach_start_workout(
    message: Message, state: FSMContext, session: AsyncSession
):
    """Открытие/продолжение тренировки. Если активная у ЭТОГО тренера есть — открываем её меню"""
    coach = (
        await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
    ).scalar_one_or_none()
    if not coach or coach.role != "coach":
        await message.answer("⛔ Только тренер может начать тренировку.")
        return

    # Все активные тренировки этого тренера (от новой к старой)
    active_workouts = (
        (
            await session.execute(
                select(Workout)
                .where(
                    Workout.status == STATUS_ACTIVE,
                    Workout.coach_id == coach.id,
                )
                .order_by(Workout.date.desc(), Workout.id.desc())
            )
        )
        .scalars()
        .all()
    )

    if active_workouts:
        # Продолжаем самую свежую тренировку, остальные активные закрываем
        active_workout = active_workouts[0]
        # Старые зависшие активные тренировки закрываем по тем же правилам,
        # чтобы они не исчезали без расчёта и начисления EXP.
        for old in active_workouts[1:]:
            old_regs = (
                await session.execute(
                    select(WorkoutRegistration).where(
                        WorkoutRegistration.workout_id == old.id
                    )
                )
            ).scalars().all()
            old_student_ids = [reg.student_id for reg in old_regs]
            old_students = {
                user.id: user
                for user in (
                    await session.scalars(
                        select(User).where(User.id.in_(old_student_ids or [0]))
                    )
                ).all()
            }
            old_logs = (
                await session.scalars(
                    select(TrickLog).where(TrickLog.workout_id == old.id)
                )
            ).all()
            old_logs_by_student = {}
            for log in old_logs:
                old_logs_by_student.setdefault(log.student_id, []).append(log)

            for old_reg in old_regs:
                old_student = old_students.get(old_reg.student_id)
                if not old_student:
                    continue
                old_result = await calculate_workout_result(
                    old_logs_by_student.get(old_student.id, []),
                    old_student,
                    session,
                )
                old_reg.training_points = old_result["training_points"]
                old_reg.training_xp = old_result["training_xp"]
                old_reg.final_result_json = json.dumps(
                    old_result, ensure_ascii=False
                )
                old_student.xp += old_result["training_xp"]
                old_level, old_level_up = await check_level_up(
                    old_student.level, old_student.xp, session
                )
                if old_level_up:
                    old_student.level = old_level
                    old_reg.caused_level_up = True
            old.status = STATUS_CLOSED
        await session.commit()

        # Выводим сообщение о продолжении тренировки и показываем сохраненный ранее пин-код
        current_students = await get_workout_students(session, active_workout.id)
        await message.answer(
            f"🏋️‍♂️ **ИДЕТ ТРЕНИРОВКА**\n\n"
            f"PIN-код для подключения учеников: `{active_workout.pin_code}`\n\n"
            f"Список спортсменов на занятии:",
            reply_markup=get_active_workout_kb(active_workout.id, current_students),
            parse_mode="Markdown",
        )
        return

    # --- ЕСЛИ ТРЕНИРОВКИ НЕТ, СОЗДАЕМ НОВУЮ С PIN-КОДОМ (владелец — тренер) ---
    new_workout = new_workout_now(coach_id=coach.id)
    session.add(new_workout)
    await session.commit()

    # Переводим тренера в состояние активности тренировки
    await state.set_state(CoachWorkoutStates.training_active)

    await message.answer(
        f"🏋️‍♂️ **Тренировка открыта!**\n\n"
        f"Сообщите ученикам этот PIN-код для подключения:\n"
        f"👉 `{new_workout.pin_code}` 👈 (нажмите, чтобы скопировать)\n\n"
        f"Ученики будут появляться в вашем списке автоматически по мере ввода кода.",
        reply_markup=get_active_workout_kb(new_workout.id, []),
        parse_mode="Markdown",
    )

    # Обновляем reply-меню: пока тренировка открыта, кнопка должна называться
    # «Продолжить тренировку», а не «Начать тренировку»
    await message.answer(
        "🏋️ Тренировка активна.",
        reply_markup=await get_coach_menu_for(session, coach.id),
    )


@router.callback_query(WorkoutAction.filter(F.action == "add_skater_to_w"))
async def add_skater_from_db_list(
    callback: CallbackQuery, callback_data: WorkoutAction, session: AsyncSession
):
    """Вывод списка спортсменов из БД, которых еще нет в текущей сессии"""
    workout_id = callback_data.workout_id

    # Субквери: кого уже добавили
    added_ids = (
        (
            await session.execute(
                select(WorkoutRegistration.student_id).where(
                    WorkoutRegistration.workout_id == workout_id
                )
            )
        )
        .scalars()
        .all()
    )

    # Достаем ТОЛЬКО учеников этого тренера (изоляция мульти-тренерства)
    coach = (
        await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
    ).scalar_one_or_none()
    stmt = select(User).where(User.role == "student", User.is_solo.is_(False))
    if coach:
        my_student_ids = (
            (
                await session.execute(
                    select(CoachStudent.student_id).where(
                        CoachStudent.coach_id == coach.id
                    )
                )
            )
            .scalars()
            .all()
        )
        stmt = stmt.where(User.id.in_(my_student_ids or [0]))
    if added_ids:
        stmt = stmt.where(User.id.not_in(added_ids))

    students = (await session.execute(stmt)).scalars().all()

    if not students:
        await callback.answer(
            "Все доступные ученики из базы данных уже на тренировке!", show_alert=True
        )
        return

    builder = InlineKeyboardBuilder()
    for skater in students:
        builder.button(
            text=skater.full_name,
            callback_data=WorkoutAction(
                action="select_skater", workout_id=workout_id, student_id=skater.id
            ),
        )
    builder.button(
        text="⬅️ Назад",
        callback_data=WorkoutAction(action="select_skater", workout_id=workout_id),
    )
    builder.adjust(1)

    await callback.message.edit_text(
        "Выберите ученика для добавления в тренировку:",
        reply_markup=builder.as_markup(),
    )


@router.callback_query(WorkoutAction.filter(F.action == "select_skater"))
async def show_skater_card_handler(
    callback: CallbackQuery, callback_data: WorkoutAction, session: AsyncSession
):
    """Хэндлер яруса карточки спортсмена.

    Логика отрисовки живет в helpers.show_skater_card_or_main_list —
    ее же напрямую импортируют trick_flow и combo_builder.
    """
    await show_skater_card_or_main_list(callback, callback_data, session)


# ==========================================
# ФИНАЛИЗАЦИЯ ТРЕНИРОВКИ И LEVEL UP
# ==========================================


@router.callback_query(WorkoutAction.filter(F.action == "finish_workout"))
async def process_finish_workout(
    callback: CallbackQuery,
    callback_data: WorkoutAction,
    state: FSMContext,
    session: AsyncSession,
):
    workout_id = callback_data.workout_id
    workout = await session.get(Workout, workout_id)

    if not workout:
        await callback.answer("Ошибка: Тренировка не найдена", show_alert=True)
        return
    if workout.status == STATUS_CLOSED:
        await callback.answer("Эта тренировка уже завершена.", show_alert=True)
        return

    # 1. Извлекаем все регистрации на эту тренировку
    registrations = (
        (
            await session.execute(
                select(WorkoutRegistration).where(
                    WorkoutRegistration.workout_id == workout_id
                )
            )
        )
        .scalars()
        .all()
    )

    if not registrations:
        # Если на тренировку никто не записался, просто закрываем её
        workout.status = STATUS_CLOSED
        await session.commit()
        await state.clear()
        await callback.message.delete()
        await callback.message.answer(
            "🏁 Тренировка завершена (учеников не было).",
            reply_markup=await get_coach_menu_for_tg(session, callback.from_user.id),
        )
        return

    # Собираем все уникальные student_id, которые есть на тренировке
    student_ids = list({reg.student_id for reg in registrations})

    # 2. Загружаем ВСЕХ нужных учеников ОДНИМ запросом через IN
    students_result = await session.execute(
        select(User).where(User.id.in_(student_ids))
    )
    # Создаем словарь {id_ученика: объект_User} для моментального поиска в памяти
    students_dict = {user.id: user for user in students_result.scalars().all()}

    # 3. Загружаем ВСЕ логи трюков для этой тренировки ОДНИМ запросом
    all_logs = (
        (
            await session.execute(
                select(TrickLog).where(TrickLog.workout_id == workout_id)
            )
        )
        .scalars()
        .all()
    )

    # Группируем логи по student_id в оперативной памяти
    logs_by_student = {}
    for log in all_logs:
        logs_by_student.setdefault(log.student_id, []).append(log)

    summary_report = "🏁 ТРЕНИРОВКА ЗАВЕРШЕНА И ПОСЧИТАНА!\n\n"
    bot_id = callback.bot.id

    for reg in list(registrations):
        # Достаем ученика из созданного словаря без запроса к БД
        student = students_dict.get(reg.student_id)
        if not student:
            continue

        # Достаем логи ученика из словаря
        student_logs = logs_by_student.get(student.id, [])

        # Ученик без записанных трюков: регистрацию удаляем, ничего не начисляем
        if not student_logs:
            await session.delete(reg)
            registrations.remove(reg)
            continue

        # Единственный финальный расчёт. Полная детализация сохраняется как снимок.
        final_result = await calculate_workout_result(student_logs, student, session)
        final_sport_score = final_result["training_points"]
        final_xp_gain = final_result["training_xp"]

        # Сохраняем итог и точные решения калькулятора для будущего /stats.
        reg.training_points = final_sport_score
        reg.training_xp = final_xp_gain
        reg.final_result_json = json.dumps(final_result, ensure_ascii=False)

        # Начисляем опыт спортсмену глобально
        student.xp += final_xp_gain

        # Проверяем Level Up
        new_level, level_upgraded = await check_level_up(
            student.level, student.xp, session
        )
        if level_upgraded:
            student.level = new_level
            # Фиксируем на регистрации: именно эта тренировка подняла уровень
            reg.caused_level_up = True
            summary_report += (
                f"🏃‍♂️ {student.full_name}:\n"
                f"Score: {final_sport_score} | EXP: +{final_xp_gain} 🔥 LEVEL UP! "
                f"Новый уровень: {new_level}!\n\n"
            )
        else:
            summary_report += (
                f"🏃‍♂️ {student.full_name}:\n"
                f"Score: {final_sport_score} | EXP: +{final_xp_gain}\n"
                f"Уровень {student.level}\n\n"
            )

    # Закрываем тренировку и сохраняем все изменения одним пакетом
    workout.status = STATUS_CLOSED
    await session.commit()

    # Уведомляем всех записанных учеников и возвращаем их в главное меню
    for reg in registrations:
        student = students_dict.get(reg.student_id)
        if not student or not student.telegram_id:
            continue

        # Исправленный StorageKey (bot_id вместо bot)
        student_state = FSMContext(
            storage=state.storage,
            key=StorageKey(
                bot_id=bot_id,
                chat_id=student.telegram_id,
                user_id=student.telegram_id,
            ),
        )
        await student_state.clear()
        try:
            await callback.bot.send_message(
                student.telegram_id,
                "🏁 Тренировка завершена тренером.\n"
                f"Ваш итог: {reg.training_points} очков, +{reg.training_xp} EXP.",
                # Тренер-спортсмен получает СВОЁ меню, обычный студент — студенческое
                reply_markup=student_menu_for(student),
            )
        except Exception:
            # Ученик мог заблокировать бота — не прерываем закрытие тренировки
            pass

    # Уведомляем зрителей, закрепленных за учениками этой тренировки
    viewers_result = await session.execute(
        select(User).where(
            User.role == "viewer",
            User.viewer_for_id.in_(student_ids),
            User.telegram_id.isnot(None),
        )
    )
    for viewer in viewers_result.scalars().all():
        reg = next(
            (r for r in registrations if r.student_id == viewer.viewer_for_id), None
        )
        if not reg:
            continue
        student = students_dict.get(reg.student_id)
        if reg.caused_level_up:
            viewer_message = (
                "🏁 Тренировка завершена тренером: \n"
                f"Score: {reg.training_points} | EXP: +{reg.training_xp} "
                f"🔥 LEVEL UP! Новый уровень: {student.level}!"
            )
        else:
            viewer_message = (
                "🏁 Тренировка завершена тренером: \n"
                f"Score: {reg.training_points} | EXP: +{reg.training_xp}"
            )
        try:
            await callback.bot.send_message(
                viewer.telegram_id,
                viewer_message,
            )
        except Exception:
            # Зритель мог заблокировать бота — не прерываем закрытие тренировки
            pass

    # Сбрасываем FSM тренера и возвращаем его в главное меню
    await state.clear()

    await callback.message.delete()
    await callback.message.answer(
        summary_report,
        reply_markup=await get_coach_menu_for_tg(session, callback.from_user.id),
    )
