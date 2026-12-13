"""Управление учениками тренера: инлайн-меню «👥 Мои ученики».

Функционал:
- инлайн-меню (добавить / изменить ученика);
- FSM-добавление ученика с инлайн-отменой;
- карточка ученика: имя, дата рождения, статус, уровень, зрители,
  удаление/открепление;
- редактирование ФИО, даты рождения, статуса (title);
- мягкое отвязывание зрителей (без удаления из БД);
- безопасное удаление/открепление ученика (soft/hard delete по истории).
"""

import logging
from datetime import datetime
from html import escape

from aiogram import Router, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select, delete, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from models import (
    STATUS_ACTIVE,
    STATUS_CLOSED,
    User,
    CoachStudent,
    WorkoutRegistration,
    TrickLog,
    Workout,
)
from states.coach_states import CoachRegistrationStates, StudentManageStates
from handlers.coach.helpers import get_coach_menu_for, get_coach_students

logger = logging.getLogger(__name__)

router = Router()

# Допустимые статусы ученика
STUDENT_TITLES = ["Новичок", "Продвинутый", "Профессионал"]


# ==========================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ==========================================


def fmt_name(name: str | None) -> str:
    return escape(name or "?")


def inline_cancel_kb(student_id: int | None = None):
    """Инлайн-кнопка отмены для FSM-сценариев управления учеником."""
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    cb = f"cancel_manage_student" if student_id else "cancel_add_student"
    builder.button(text="❌ Отмена", callback_data=cb)
    return builder.as_markup()


async def cancel_from_fsm(message: Message, state: FSMContext, session: AsyncSession):
    """Отмена FSM-сценария по кнопке «❌ Отмена»: чистим стейт и возвращаем меню."""
    await state.clear()
    coach = await get_coach_by_tg(session, message.from_user.id)
    markup = await get_coach_menu_for(session, coach.id) if coach else None
    await message.answer(
        "❌ Действие отменено. Возвращаю вас в главное меню.", reply_markup=markup
    )


async def get_coach_by_tg(session: AsyncSession, telegram_id: int) -> User | None:
    return (
        await session.execute(select(User).where(User.telegram_id == telegram_id))
    ).scalar_one_or_none()


async def students_list_kb(coach_id: int, session: AsyncSession):
    """Инлайн-список учеников тренера, отсортированный по имени."""
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    students = sorted(
        await get_coach_students(session, coach_id), key=lambda s: s.full_name or ""
    )
    builder = InlineKeyboardBuilder()
    for st in students:
        builder.button(
            text=f"{st.full_name} (ID {st.id})",
            callback_data=f"edit_student_{st.id}",
        )
    builder.button(text="🔙 Назад", callback_data="student_menu_back")
    builder.adjust(1)
    return builder.as_markup()


# ==========================================
# ГЛАВНОЕ ИНЛАЙН-МЕНЮ УЧЕНИКОВ
# ==========================================


@router.message(F.text == "👥 Мои ученики")
async def my_students_menu(message: Message, session: AsyncSession):
    coach = await get_coach_by_tg(session, message.from_user.id)
    if not coach or coach.role != "coach":
        await message.answer("⛔ Меню учеников доступно только тренерам.")
        return

    count = len(await get_coach_students(session, coach.id))
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить ученика", callback_data="student_add")
    builder.button(text="✏️ Редактировать ученика", callback_data="student_edit_list")
    builder.adjust(1)

    await message.answer(
        f"👥 <b>Мои ученики</b>\n\nВсего учеников: <b>{count}</b>\n"
        "Выберите действие:",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "student_menu_back")
async def cb_student_menu_back(callback: CallbackQuery, session: AsyncSession):
    """Назад из списка учеников в инлайн-меню."""
    coach = await get_coach_by_tg(session, callback.from_user.id)
    if not coach:
        await callback.answer("Профиль не найден", show_alert=True)
        return
    count = len(await get_coach_students(session, coach.id))
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить ученика", callback_data="student_add")
    builder.button(text="✏️ Редактировать ученика", callback_data="student_edit_list")
    builder.adjust(1)
    await callback.message.edit_text(
        f"👥 <b>Мои ученики</b>\n\nВсего учеников: <b>{count}</b>\nВыберите действие:",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await callback.answer()


# ==========================================
# ДОБАВЛЕНИЕ УЧЕНИКА (FSM)
# ==========================================


@router.callback_query(F.data == "student_add")
async def cb_student_add_start(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    await state.set_state(CoachRegistrationStates.waiting_for_name)
    await callback.message.edit_text("📝 <b>Добавление ученика</b>")
    await callback.message.answer(
        "Введите <b>Фамилию и Имя</b> нового ученика:",
        reply_markup=inline_cancel_kb(None),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "cancel_add_student")
async def cb_cancel_add_student(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    """Инлайн-отмена добавления ученика: чистим стейт, возвращаем меню тренера."""
    await state.clear()
    coach = await get_coach_by_tg(session, callback.from_user.id)
    markup = await get_coach_menu_for(session, coach.id) if coach else None
    await callback.message.edit_text("❌ Добавление отменено.")
    await callback.message.answer("Возвращаю вас в главное меню.", reply_markup=markup)
    await callback.answer()


@router.message(CoachRegistrationStates.waiting_for_name)
async def student_add_name(message: Message, state: FSMContext, session: AsyncSession):
    full_name = message.text.strip() if message.text else ""
    if full_name == "❌ Отмена":
        await cancel_from_fsm(message, state, session)
        return
    if len(full_name) < 3 or " " not in full_name:
        await message.answer("⚠️ Введите корректно Фамилию и Имя через пробел:")
        return
    await state.update_data(full_name=full_name)
    await state.set_state(CoachRegistrationStates.waiting_for_birth_date)
    await message.answer(
        f"Имя принято: <b>{escape(full_name)}</b>.\n"
        "Теперь введите <b>дату рождения</b> (ДД.ММ.ГГГГ):",
        parse_mode="HTML",
    )


@router.message(CoachRegistrationStates.waiting_for_birth_date)
async def student_add_birth_date(
    message: Message, state: FSMContext, session: AsyncSession
):
    date_text = message.text.strip() if message.text else ""
    # Инлайн/Reply-отмена должна работать и на этапе ввода даты
    if date_text == "❌ Отмена":
        await cancel_from_fsm(message, state, session)
        return
    try:
        birth_date = datetime.strptime(date_text, "%d.%m.%Y").date()
    except ValueError:
        await message.answer("⚠️ Неверный формат даты. Используйте ДД.ММ.ГГГГ:")
        return

    data = await state.get_data()
    new_student = User(
        telegram_id=None,
        full_name=data.get("full_name"),
        birth_date=birth_date,
        role="student",
        is_approved=True,
    )
    session.add(new_student)
    await session.flush()

    coach = await get_coach_by_tg(session, message.from_user.id)
    if coach:
        session.add(CoachStudent(coach_id=coach.id, student_id=new_student.id))
    await session.commit()
    await state.clear()

    markup = await get_coach_menu_for(session, coach.id if coach else None)
    await message.answer(
        f"🎉 Профиль ученика <b>{escape(new_student.full_name)}</b> успешно создан!",
        reply_markup=markup,
        parse_mode="HTML",
    )


# ==========================================
# СПИСОК УЧЕНИКОВ ДЛЯ РЕДАКТИРОВАНИЯ
# ==========================================


@router.callback_query(F.data == "student_edit_list")
async def cb_student_edit_list(callback: CallbackQuery, session: AsyncSession):
    coach = await get_coach_by_tg(session, callback.from_user.id)
    if not coach:
        await callback.answer("Профиль не найден", show_alert=True)
        return
    students = await get_coach_students(session, coach.id)
    if not students:
        await callback.answer("У вас пока нет учеников", show_alert=True)
        return
    await callback.message.edit_text(
        "✏️ <b>Выберите ученика:</b>",
        reply_markup=await students_list_kb(coach.id, session),
        parse_mode="HTML",
    )
    await callback.answer()


# ==========================================
# КАРТОЧКА УЧЕНИКА
# ==========================================


async def student_card_kb(student_id: int, session: AsyncSession | None = None):
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    has_tg = False
    if session is not None:
        st = await session.get(User, student_id)
        has_tg = bool(st and st.telegram_id)

    builder = InlineKeyboardBuilder()
    builder.button(text="📝 Имя", callback_data=f"st_name_{student_id}")
    builder.button(text="🎂 Дата рождения", callback_data=f"st_birth_{student_id}")
    builder.button(text="🏅 Статус", callback_data=f"st_title_{student_id}")
    # Кнопка привязки видна только ученикам без Telegram
    if not has_tg:
        builder.button(
            text="🔗 Привязать Telegram", callback_data=f"st_tg_{student_id}"
        )
    builder.button(text="👀 Зрители", callback_data=f"st_viewers_{student_id}")
    builder.button(text="❌ Удалить/Открепить", callback_data=f"st_del_{student_id}")
    builder.button(text="🔙 Назад", callback_data="student_edit_list")
    builder.adjust(1)
    return builder.as_markup()


async def render_student_card(session: AsyncSession, student_id: int) -> str:
    student = await session.get(User, student_id)
    viewers = (
        (
            await session.execute(
                select(User).where(
                    User.viewer_for_id == student_id, User.role == "viewer"
                )
            )
        )
        .scalars()
        .all()
    )
    status = student.title if student.title in STUDENT_TITLES else "Новичок"
    return (
        f"👤 <b>{escape(student.full_name)}</b>\n"
        f"🎂 Дата рождения: <b>{student.birth_date.strftime('%d.%m.%Y') if student.birth_date else '—'}</b>\n"
        f"🏅 Статус: <b>{escape(status)}</b>\n"
        f"🎮 Уровень: <b>{student.level}</b> (XP: {student.xp})\n"
        f"👀 Зрителей: <b>{len(viewers)}</b>"
    )


@router.callback_query(F.data.startswith("edit_student_"))
async def cb_edit_student(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    await state.clear()
    student_id = int(callback.data.split("_")[-1])
    # Проверяем, что ученик действительно закреплен за этим тренером
    coach = await get_coach_by_tg(session, callback.from_user.id)
    if not coach:
        await callback.answer("Профиль не найден", show_alert=True)
        return
    link = (
        await session.execute(
            select(CoachStudent).where(
                CoachStudent.coach_id == coach.id,
                CoachStudent.student_id == student_id,
            )
        )
    ).scalar_one_or_none()
    if not link:
        await callback.answer("Этот ученик не закреплен за вами", show_alert=True)
        return

    await callback.message.edit_text(
        await render_student_card(session, student_id),
        reply_markup=await student_card_kb(student_id, session),
        parse_mode="HTML",
    )
    await callback.answer()


# ==========================================
# РЕДАКТИРОВАНИЕ: ИМЯ
# ==========================================


@router.callback_query(F.data.startswith("st_name_"))
async def cb_edit_name(callback: CallbackQuery, state: FSMContext):
    student_id = int(callback.data.split("_")[-1])
    await state.set_state(StudentManageStates.waiting_for_name)
    await state.update_data(student_id=student_id)
    from keyboards.coach_kb import get_students_cancel_kb

    await callback.message.answer(
        "📝 Введите новое <b>Фамилию и Имя</b> ученика:",
        reply_markup=get_students_cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(StudentManageStates.waiting_for_name)
async def student_edit_name(message: Message, state: FSMContext, session: AsyncSession):
    full_name = message.text.strip() if message.text else ""
    if full_name == "❌ Отмена":
        await cancel_from_fsm(message, state, session)
        return
    if len(full_name) < 3 or " " not in full_name:
        await message.answer("⚠️ Введите корректно Фамилию и Имя через пробел:")
        return
    data = await state.get_data()
    student = await session.get(User, data["student_id"])
    if student:
        student.full_name = full_name
        await session.commit()
    await state.clear()
    await message.answer(
        f"✅ Имя обновлено: <b>{escape(full_name)}</b>", parse_mode="HTML"
    )
    await reopen_student_card(message, session, data["student_id"])


# ==========================================
# РЕДАКТИРОВАНИЕ: ДАТА РОЖДЕНИЯ
# ==========================================


@router.callback_query(F.data.startswith("st_birth_"))
async def cb_edit_birth(callback: CallbackQuery, state: FSMContext):
    student_id = int(callback.data.split("_")[-1])
    await state.set_state(StudentManageStates.waiting_for_birth_date)
    await state.update_data(student_id=student_id)
    from keyboards.coach_kb import get_students_cancel_kb

    await callback.message.answer(
        "🎂 Введите новую <b>дату рождения</b> (ДД.ММ.ГГГГ):",
        reply_markup=get_students_cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(StudentManageStates.waiting_for_birth_date)
async def student_edit_birth(
    message: Message, state: FSMContext, session: AsyncSession
):
    date_text = message.text.strip() if message.text else ""
    if date_text == "❌ Отмена":
        await cancel_from_fsm(message, state, session)
        return
    try:
        birth_date = datetime.strptime(date_text, "%d.%m.%Y").date()
    except ValueError:
        await message.answer("⚠️ Неверный формат даты. Используйте ДД.ММ.ГГГГ:")
        return
    data = await state.get_data()
    student = await session.get(User, data["student_id"])
    if student:
        student.birth_date = birth_date
        await session.commit()
    await state.clear()
    await message.answer("✅ Дата рождения обновлена.")
    await reopen_student_card(message, session, data["student_id"])


# ==========================================
# РЕДАКТИРОВАНИЕ: ПРИВЯЗКА TELEGRAM
# ==========================================


# ВАЖНО: только строго st_tg_{id} (без суффиксов), иначе перехватываем
# st_tg_confirm_{id} и зацикливаем ввод ID.
@router.callback_query(F.data.regexp(r"^st_tg_(\d+)$"))
async def cb_link_tg_start(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    student_id = int(callback.data.split("_")[-1])
    student = await session.get(User, student_id)
    # Защита: у ученика уже есть Telegram — кнопка должна быть скрыта,
    # но на случай старого инлайн-сообщения сообщаем и не входим в FSM.
    if student and student.telegram_id:
        await callback.answer(
            f"⚠️ У ученика уже есть привязка к Telegram (ID {student.telegram_id}).",
            show_alert=True,
        )
        return
    await state.set_state(StudentManageStates.waiting_for_tg_id)
    await state.update_data(student_id=student_id)
    from keyboards.coach_kb import get_students_cancel_kb

    await callback.message.answer(
        "🔗 Введите <b>Telegram ID</b> ученика "
        "(число, можно получить через @userinfobot):",
        reply_markup=get_students_cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(StudentManageStates.waiting_for_tg_id)
async def student_link_tg_input(
    message: Message, state: FSMContext, session: AsyncSession
):
    text = message.text.strip() if message.text else ""
    if text == "❌ Отмена":
        await cancel_from_fsm(message, state, session)
        return
    if not text.lstrip("-").isdigit():
        await message.answer("⚠️ Telegram ID — это число. Введите его еще раз:")
        return
    tg_id = int(text)
    # Ищем пользователя с таким TG ID: он может существовать как соло-спортсмен
    existing = (
        await session.execute(select(User).where(User.telegram_id == tg_id))
    ).scalar_one_or_none()
    data = await state.get_data()
    student_id = data["student_id"]
    if existing and existing.id != student_id:
        if await is_empty_solo(session, existing):
            # Соло-спортсмен без истории — можно привязать (усыновление профиля)
            await state.update_data(pending_tg_id=tg_id, adopt_solo=True)
            student = await session.get(User, student_id)
            if not student:
                await state.clear()
                await message.answer("⚠️ Ученик не найден.")
                return
            await message.answer(
                f"🔗 Пользователь с этим Telegram ID уже есть в базе — "
                f"соло-спортсмен <b>{escape(existing.full_name or '?')}</b> "
                "(без истории тренировок).\n\n"
                f"Привязать этот ID к ученику "
                f"<b>{escape(student.full_name)}</b>? "
                "Пустой соло-профиль будет удален, вся история останется у ученика:",
                reply_markup=InlineKeyboardBuilder()
                .button(
                    text="✅ Подтвердить",
                    callback_data=f"st_tg_confirm_{student_id}",
                )
                .button(text="❌ Отмена", callback_data="cancel_manage_student")
                .adjust(1)
                .as_markup(),
                parse_mode="HTML",
            )
            await state.set_state(None)
            return
        await message.answer(
            f"⚠️ Этот Telegram ID уже привязан к профилю "
            f"<b>{escape(existing.full_name or '?')}</b> (ID {existing.id}). "
            "Введите другой ID:",
            parse_mode="HTML",
        )
        return
    await state.update_data(pending_tg_id=tg_id, adopt_solo=False)
    student = await session.get(User, student_id)
    if not student:
        await state.clear()
        await message.answer("⚠️ Ученик не найден.")
        return
    await message.answer(
        f"🔗 Привязать Telegram ID <b>{tg_id}</b> к ученику "
        f"<b>{escape(student.full_name if student else '?')}</b>?",
        reply_markup=InlineKeyboardBuilder()
        .button(text="✅ Подтвердить", callback_data=f"st_tg_confirm_{student_id}")
        .button(text="❌ Отмена", callback_data="cancel_manage_student")
        .adjust(1)
        .as_markup(),
        parse_mode="HTML",
    )
    # Выходим из стейта, ожидаем подтверждение инлайн-кнопкой
    await state.set_state(None)


@router.callback_query(F.data.startswith("st_tg_confirm_"))
async def cb_link_tg_confirm(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    student_id = int(callback.data.split("_")[-1])
    data = await state.get_data()
    tg_id = data.get("pending_tg_id")
    adopt_solo = bool(data.get("adopt_solo"))
    if tg_id is None:
        await callback.answer("Сначала введите Telegram ID", show_alert=True)
        return
    student = await session.get(User, student_id)
    if not student:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    # Проверяем занятость ID другим профилем
    existing = (
        await session.execute(select(User).where(User.telegram_id == tg_id))
    ).scalar_one_or_none()
    if existing and existing.id != student_id:
        # Соло-пустой пользователь: усыновляем его профиль вместо конфликта
        if not await is_empty_solo(session, existing):
            await callback.answer(
                "Этот Telegram ID уже привязан к другому профилю", show_alert=True
            )
            return
        adopt_solo = True

    if adopt_solo and existing:
        # Слияние профилей: ПУСТОЙ соло-профиль (existing) удаляем,
        # а его Telegram ID переезжает на ПОЛНЫЙ профиль ученика (student)
        # со всей историей тренировок, логами, уровнем и XP.
        # Имя/дата/телефон/статус ученика не трогаются.
        solo_full_name = existing.full_name
        solo_id = existing.id

        # 1) Закрываем холостые соло-тренировки соло-профиля (логов на них
        #    нет — is_empty_solo проверил), удаления тренировок не делаем.
        solo_reg_ids = (
            (
                await session.execute(
                    select(WorkoutRegistration.id).where(
                        WorkoutRegistration.student_id == solo_id,
                        WorkoutRegistration.workout_id.in_(
                            select(Workout.id).where(
                                Workout.is_solo.is_(True),
                                Workout.status == STATUS_ACTIVE,
                            )
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        if solo_reg_ids:
            # Сначала запоминаем ID тренировок (после удаления регистраций
            # подзапрос по ним уже ничего не вернет), затем чистим регистрации
            # и закрываем тренировки по явному списку.
            solo_workout_ids = (
                (
                    await session.execute(
                        select(WorkoutRegistration.workout_id).where(
                            WorkoutRegistration.id.in_(solo_reg_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            await session.execute(
                delete(WorkoutRegistration).where(
                    WorkoutRegistration.id.in_(solo_reg_ids)
                )
            )
            await session.execute(
                update(Workout)
                .where(
                    Workout.id.in_(solo_workout_ids),
                    Workout.is_solo.is_(True),
                    Workout.status == STATUS_ACTIVE,
                )
                .values(status=STATUS_CLOSED)
            )

        # 2) Переносим оставшиеся записи/логи соло-профиля на профиль ученика
        #    (на всякий случай — у пустого их быть не должно, но безопасно).
        await session.execute(
            update(WorkoutRegistration)
            .where(WorkoutRegistration.student_id == solo_id)
            .values(student_id=student.id)
        )
        await session.execute(
            update(TrickLog)
            .where(TrickLog.student_id == solo_id)
            .values(student_id=student.id)
        )

        # 3) Удаляем соло-профиль и назначаем его TG ID полному профилю
        await session.execute(
            delete(CoachStudent).where(CoachStudent.student_id == solo_id)
        )
        await session.delete(existing)
        await session.flush()
        student.telegram_id = tg_id

        # 4) Перекрепляем связь тренер-ученик (связь на student уже должна быть)
        coach = await get_coach_by_tg(session, callback.from_user.id)
        if coach:
            link = (
                await session.execute(
                    select(CoachStudent).where(
                        CoachStudent.coach_id == coach.id,
                        CoachStudent.student_id == student.id,
                    )
                )
            ).scalar_one_or_none()
            if not link:
                session.add(CoachStudent(coach_id=coach.id, student_id=student.id))
        await session.flush()
        adopt = student
        student_id = student.id
        draft_full_name = solo_full_name
    else:
        adopt = None
        draft_full_name = None

    student = await session.get(User, student_id)
    student.telegram_id = tg_id
    await session.commit()
    await state.clear()

    # Подтягиваем аватарку из Telegram (если есть), телефон не трогаем
    photo_note = ""
    try:
        photos = await callback.bot.get_user_profile_photos(user_id=tg_id, limit=1)
        if photos.total_count > 0:
            student.photo_file_id = photos.photos[0][-1].file_id
            await session.commit()
            photo_note = "\n🖼 Аватарка подтянута из Telegram."
    except Exception as e:
        logger.warning(f"Не удалось получить фото для {tg_id}: {e}")

    try:
        await callback.bot.send_message(
            chat_id=tg_id,
            text=(
                "👋 Ваш Telegram привязан к профилю ученика "
                f"<b>{escape(student.full_name)}</b>."
            ),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"Не удалось уведомить ученика {student_id}: {e}")

    done_text = (
        f"✅ Telegram ID <b>{tg_id}</b> привязан к ученику "
        f"<b>{escape(adopt.full_name)}</b> (ID {adopt.id}) — вся история сохранена."
        + (
            f"\n🗑 Пустой соло-профиль «{escape(draft_full_name)}» удален."
            if draft_full_name
            else ""
        )
        if adopt_solo and adopt
        else f"✅ Telegram ID <b>{tg_id}</b> привязан."
    )
    await callback.message.edit_text(
        done_text + photo_note,
        parse_mode="HTML",
    )
    await callback.message.answer(
        await render_student_card(session, student_id),
        reply_markup=await student_card_kb(student_id, session),
        parse_mode="HTML",
    )
    await callback.answer("Привязано")


# ==========================================
# РЕДАКТИРОВАНИЕ: СТАТУС (TITLE)
# ==========================================


@router.callback_query(F.data.regexp(r"^st_title_set_(\d+)_.+"))
async def cb_set_title(callback: CallbackQuery, session: AsyncSession):
    # формат: st_title_set_{student_id}_{title}
    # ВАЖНО: этот хендлер должен идти ДО cb_edit_title (префикс st_title_ пересекается)
    parts = callback.data.split("_", 4)  # ['st', 'title', 'set', id, title]
    student_id = int(parts[3])
    title = parts[4] if len(parts) > 4 else "Новичок"
    if title not in STUDENT_TITLES:
        title = "Новичок"
    student = await session.get(User, student_id)
    if student:
        student.title = title
        await session.commit()
    await callback.message.edit_text(
        await render_student_card(session, student_id),
        reply_markup=await student_card_kb(student_id, session),
        parse_mode="HTML",
    )
    await callback.answer(f"Статус: {title}")


@router.callback_query(F.data.regexp(r"^st_title_(\d+)$"))
async def cb_edit_title(callback: CallbackQuery, session: AsyncSession):
    student_id = int(callback.data.split("_")[-1])
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    for t in STUDENT_TITLES:
        builder.button(text=t, callback_data=f"st_title_set_{student_id}_{t}")
    builder.button(text="🔙 Назад", callback_data=f"edit_student_{student_id}")
    builder.adjust(1)
    await callback.message.edit_text(
        "🏅 <b>Выберите статус ученика</b>\n" "(доступно только три варианта):",
        reply_markup=builder.as_markup(),
        parse_mode="HTML",
    )
    await callback.answer()


# ==========================================
# ЗРИТЕЛИ УЧЕНИКА (МЯГКОЕ ОТВЯЗЫВАНИЕ)
# ==========================================


@router.callback_query(F.data.startswith("st_viewers_"))
async def cb_viewers_list(callback: CallbackQuery, session: AsyncSession):
    student_id = int(callback.data.split("_")[-1])
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    viewers = (
        (
            await session.execute(
                select(User).where(
                    User.viewer_for_id == student_id, User.role == "viewer"
                )
            )
        )
        .scalars()
        .all()
    )

    builder = InlineKeyboardBuilder()
    if viewers:
        for v in viewers:
            builder.button(
                text=f"🚫 Отвязать: {v.full_name} (ID {v.id})",
                callback_data=f"st_viewer_del_{student_id}_{v.id}",
            )
    else:
        pass
    builder.button(text="🔙 Назад", callback_data=f"edit_student_{student_id}")
    builder.adjust(1)

    text = (
        f"👀 <b>Зрители ученика</b>\n\n"
        + "\n".join(
            f"• {escape(v.full_name or '?')} (ID {v.id})"
            + (f" — {escape(v.relation)}" if v.relation else "")
            for v in viewers
        )
        if viewers
        else "👀 <b>Зрители ученика</b>\n\nЗрителей пока нет."
    )
    await callback.message.edit_text(
        text, reply_markup=builder.as_markup(), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("st_viewer_del_"))
async def cb_viewer_detach(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext
):
    # формат: st_viewer_del_{student_id}_{viewer_id}
    parts = callback.data.split("_")
    student_id, viewer_id = int(parts[3]), int(parts[4])
    viewer = await session.get(User, viewer_id)
    if viewer and viewer.role == "viewer":
        # Мягкое отвязывание: физического удаления из БД нет
        viewer.role = "student"
        viewer.is_approved = False
        viewer.viewer_for_id = None
        viewer.relation = None
        await session.commit()

        if viewer.telegram_id:
            try:
                await callback.bot.send_message(
                    chat_id=viewer.telegram_id,
                    text=(
                        "👋 Вас отвязали от ученика.\n"
                        "Вы можете зарегистрироваться заново через /start."
                    ),
                )
            except Exception as e:
                logger.warning(f"Не удалось уведомить зрителя {viewer_id}: {e}")
    await callback.message.edit_text(
        await render_student_card(session, student_id),
        reply_markup=await student_card_kb(student_id, session),
        parse_mode="HTML",
    )
    await callback.answer("Зритель отвязан")


# ==========================================
# УДАЛЕНИЕ / ОТКРЕПЛЕНИЕ УЧЕНИКА
# ==========================================


async def check_student_history(session: AsyncSession, student: User) -> bool:
    """Есть ли у ученика история тренировок/логов или прогресс (lvl>1, xp>0)."""
    if student.level > 1 or student.xp > 0:
        return True
    reg = await session.execute(
        select(WorkoutRegistration.id)
        .where(WorkoutRegistration.student_id == student.id)
        .limit(1)
    )
    if reg.scalar_one_or_none() is not None:
        return True
    log = await session.execute(
        select(TrickLog.id).where(TrickLog.student_id == student.id).limit(1)
    )
    return log.scalar_one_or_none() is not None


async def is_empty_solo(session: AsyncSession, user: User) -> bool:
    """Соло-спортсмен с нулевой историей: ни тренировок у тренера, ни логов,
    ни прогресса. Собственные незакрытые соло-тренировки (Workout.is_solo)
    историей не считаются и привязке не мешают."""
    if user.role != "student" or not user.is_solo:
        return False
    if user.level > 1 or user.xp > 0:
        return False
    # Записи на тренировки тренера (не свои соло)
    reg = await session.execute(
        select(WorkoutRegistration.id)
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id == user.id,
            Workout.is_solo.is_(False),
        )
        .limit(1)
    )
    if reg.scalar_one_or_none() is not None:
        return False
    log = await session.execute(
        select(TrickLog.id).where(TrickLog.student_id == user.id).limit(1)
    )
    return log.scalar_one_or_none() is None


async def has_pending_registrations(session: AsyncSession, student_id: int) -> bool:
    """Есть ли у ученика записи на ещё не закрытые (активные) тренировки."""
    res = await session.execute(
        select(func.count())
        .select_from(WorkoutRegistration)
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id == student_id,
            Workout.status == STATUS_ACTIVE,
        )
    )
    return (res.scalar() or 0) > 0


async def delete_confirm_kb(student: User, has_history: bool, allow_soft: bool = True):
    # allow_soft=False — для локальных пустых учеников: кнопка «Открепить»
    # скрыта (открепление локальных пока в разработке), доступно только
    # полное удаление навсегда.
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    if has_history and allow_soft:
        # Soft delete: только открепление с сохранением истории
        builder.button(
            text="⚠️ Открепить (сохранить историю)",
            callback_data=f"st_del_soft_{student.id}",
        )
    elif not has_history:
        if allow_soft:
            builder.button(
                text="⚠️ Открепить", callback_data=f"st_del_soft_{student.id}"
            )
        builder.button(
            text="🗑 Удалить навсегда", callback_data=f"st_del_hard_{student.id}"
        )
    builder.button(text="🔙 Назад", callback_data=f"edit_student_{student.id}")
    builder.adjust(1)
    return builder.as_markup()


@router.callback_query(F.data.startswith("st_del_"))
async def cb_delete_confirm(callback: CallbackQuery, session: AsyncSession):
    # формат: st_del_{id} | st_del_soft_{id} | st_del_hard_{id}
    rest = callback.data[len("st_del_") :]
    if rest.startswith("soft_"):
        await do_delete(callback, session, "soft", int(rest[5:]))
        return
    if rest.startswith("hard_"):
        await do_delete(callback, session, "hard", int(rest[5:]))
        return
    # st_del_{id} — экран подтверждения
    student_id = int(rest)
    student = await session.get(User, student_id)
    coach = await get_coach_by_tg(session, callback.from_user.id)
    if not student or not coach:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    link = (
        await session.execute(
            select(CoachStudent).where(
                CoachStudent.coach_id == coach.id,
                CoachStudent.student_id == student_id,
            )
        )
    ).scalar_one_or_none()
    if not link:
        await callback.answer("Этот ученик не закреплен за вами", show_alert=True)
        return

    has_history = await check_student_history(session, student)
    has_pending = await has_pending_registrations(session, student_id)

    is_local = student.telegram_id is None
    # Локальный ученик с историей/прогрессом: операция пока в разработке.
    if is_local and has_history:
        await callback.answer("🚧 Операция в разработке.", show_alert=True)
        return
    # Локальный пустой: запрещаем удаление, если есть активные записи на тренировки.
    if is_local and has_pending:
        await callback.answer(
            "⚠️ У ученика есть активная запись на тренировку.", show_alert=True
        )
        return

    if has_history:
        warning = (
            "⚠️ <b>У ученика есть история тренировок и/или прогресс.</b>\n"
            "Его можно только <b>открепить</b> — профиль и история сохранятся."
        )
    else:
        warning = (
            "⚠️ Ученик без истории тренировок.\n"
            "Его можно <b>удалить навсегда</b> вместе с профилем."
        )

    await callback.message.edit_text(
        f"🗑 <b>Удаление/Открепление</b>\n\n{warning}\n\n"
        f"Ученик: <b>{escape(student.full_name)}</b>",
        reply_markup=await delete_confirm_kb(
            student, has_history, allow_soft=not is_local
        ),
        parse_mode="HTML",
    )
    await callback.answer()


async def do_delete(
    callback: CallbackQuery, session: AsyncSession, action: str, student_id: int
):
    student = await session.get(User, student_id)
    coach = await get_coach_by_tg(session, callback.from_user.id)
    if not student or not coach:
        await callback.answer("Ученик не найден", show_alert=True)
        return

    # Открепление локальных учеников пока в разработке
    if action == "soft" and student.telegram_id is None:
        await callback.answer("🚧 Операция в разработке.", show_alert=True)
        return

    # Hard delete локального ученика: запрет при активных записях на тренировки
    if action == "hard" and student.telegram_id is None:
        if await has_pending_registrations(session, student_id):
            await callback.answer(
                "⚠️ У ученика есть активная запись на тренировку.", show_alert=True
            )
            return

    if action == "soft":
        # Удаляем только связь тренер-ученик, профиль остается
        await session.execute(
            delete(CoachStudent).where(
                CoachStudent.coach_id == coach.id,
                CoachStudent.student_id == student_id,
            )
        )
        student.is_approved = False
        # is_solo не трогаем: ученик сам выберет путь при следующем /start
        await session.commit()
        if student.telegram_id:
            try:
                await callback.bot.send_message(
                    chat_id=student.telegram_id,
                    text=(
                        f"👋 Тренер открепил вас.\n"
                        "История тренировок сохранена. "
                        "Выберите дальнейший путь через /start."
                    ),
                )
            except Exception as e:
                logger.warning(f"Не удалось уведомить ученика {student_id}: {e}")
        await callback.message.edit_text(
            f"✅ Ученик <b>{escape(student.full_name)}</b> откреплен. История сохранена.",
            parse_mode="HTML",
        )
        await callback.answer("Откреплено")
    else:
        # Hard delete: ученик пустой (lvl=1, xp=0, без тренировок и логов)
        if await check_student_history(session, student):
            await callback.answer(
                "У ученика есть история — только открепление", show_alert=True
            )
            return
        full_name = student.full_name
        tg = student.telegram_id
        await session.execute(
            delete(CoachStudent).where(CoachStudent.student_id == student_id)
        )
        await session.delete(student)
        await session.commit()
        if tg:
            try:
                await callback.bot.send_message(
                    chat_id=tg,
                    text="🗑 Ваш профиль был удален тренером. Зарегистрируйтесь заново через /start.",
                )
            except Exception as e:
                logger.warning(f"Не удалось уведомить ученика {student_id}: {e}")
        await callback.message.edit_text(
            f"🗑 Ученик <b>{escape(full_name or '')}</b> удален навсегда.",
            parse_mode="HTML",
        )
        await callback.answer("Удалено")


@router.callback_query(F.data.startswith("st_transfer_"))
async def cb_transfer_student(callback: CallbackQuery):
    """Заглушка передачи ученика другому тренеру."""
    await callback.answer("🚧 В разработке", show_alert=True)


# ==========================================
# ОБЩАЯ ИНЛАЙН-ОТМЕНА FSM УПРАВЛЕНИЯ УЧЕНИКОМ
# ==========================================


@router.callback_query(
    StateFilter(StudentManageStates), F.data == "cancel_manage_student"
)
async def cb_cancel_manage(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession
):
    data = await state.get_data()
    student_id = data.get("student_id")
    await state.clear()
    if student_id:
        await callback.message.edit_text(
            await render_student_card(session, student_id),
            reply_markup=await student_card_kb(student_id, session),
            parse_mode="HTML",
        )
    else:
        await callback.message.edit_text("❌ Отменено.")
    await callback.answer()


async def reopen_student_card(message: Message, session: AsyncSession, student_id: int):
    """После успешного редактирования заново показываем карточку ученика."""
    await message.answer(
        await render_student_card(session, student_id),
        reply_markup=await student_card_kb(student_id, session),
        parse_mode="HTML",
    )
