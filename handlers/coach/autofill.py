"""Автозаполнение тренировки трюками из прошлого раза.

При входе спортсмена в контекст тренировки (тренер добавил его на занятие,
спортсмен подключился по PIN или начал личную тренировку) бот предлагает
чек-бокс с одиночными трюками ПОСЛЕДНЕЙ закрытой тренировки спортсмена:

> Из прошлой тренировки (№93 от 01.12.2026):
> ☑ полоса-змея — 20 конусов
> ☑ FISH — 10 конусов
> ☐ CROSS — 10 конусов
>
> [✅ Добавить выбранное] [❌ Пропустить]

Источник данных — ТОЛЬКО лог (trick_logs) прошлой тренировки:
  * combo_id is null (связки не переносим);
  * дедупликация по trick_id — берется попытка с максимальным calculated_points;
  * quantity / cone_line / execution_multiplier предзаполняются из этой попытки;
  * сортировка по calculated_points по возрастанию (минимальное сверху).

Никакой финализации (final_result_json), ТОП-8/ТОП-12, порогов и анализа
нескольких тренировок — строго по ТЗ.

Отметки (picked) НЕ хранятся в FSM: состояние чек-бокса закодировано
битовой маской прямо в callback_data кнопок (AutofillAction.mask).
Благодаря этому чек-бокс работает ИДЕНТИЧНО для любой роли нажимающего:
студент, тренер-студент, соло-студент и тренер, добавляющий трюки
спортсмену со своей стороны, — один и тот же набор кнопок и хендлеров.
"""

from datetime import timezone
from typing import Optional

from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from aiogram.fsm.context import (
    FSMContext,
)  # noqa: F401 — параметр state в try_send_autofill_prompt
from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from models import (
    User,
    Workout,
    WorkoutRegistration,
    Trick,
    TrickLog,
    STATUS_CLOSED,
)
from calculator import calculate_single_trick

router = Router()


class AutofillAction(CallbackData, prefix="autof"):
    action: str  # "toggle", "apply", "skip"
    workout_id: int
    student_id: int
    # Битовая маска отмеченных пунктов: бит i == 1 -> items[i] отмечен.
    # Порядок items детерминирован (get_last_closed_tricks), поэтому маску
    # можно таскать в самих кнопках без FSM и без записи в БД.
    mask: int = 0
    trick_id: Optional[int] = None


# =====================================================================
# СБОР ДАННЫХ ИЗ ЛОГА ПОСЛЕДНЕЙ ЗАКРЫТОЙ ТРЕНИРОВКИ
# =====================================================================


async def get_last_closed_tricks(session: AsyncSession, student_id: int):
    """[(log, trick), ...] — одиночные трюки последней закрытой тренировки.

    Дедупликация: один trick_id -> одна (лучшая по очкам) попытка.
    Сортировка по calculated_points по возрастанию.
    Возвращает (workout, items) или (None, []).
    """
    # Последняя закрытая тренировка, где у спортсмена есть логи
    last_workout = (
        (
            await session.execute(
                select(Workout)
                .join(WorkoutRegistration, WorkoutRegistration.workout_id == Workout.id)
                .join(TrickLog, TrickLog.workout_id == Workout.id)
                .where(
                    WorkoutRegistration.student_id == student_id,
                    Workout.status == STATUS_CLOSED,
                    TrickLog.student_id == student_id,
                )
                .order_by(Workout.date.desc(), Workout.id.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if not last_workout:
        return None, []

    # Все одиночные логи этой тренировки
    logs = (
        (
            await session.execute(
                select(TrickLog).where(
                    TrickLog.workout_id == last_workout.id,
                    TrickLog.student_id == student_id,
                    TrickLog.combo_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not logs:
        return None, []

    # Дедупликация по trick_id — оставляем лучшую попытку (макс. очки)
    best: dict[int, TrickLog] = {}
    for log in logs:
        cur = best.get(log.trick_id)
        if cur is None or (log.calculated_points or 0) > (cur.calculated_points or 0):
            best[log.trick_id] = log

    # Если одиночных трюков нет (были только связки) — автозаполнение неприменимо
    if not best:
        return None, []

    tricks = {
        t.id: t
        for t in (
            await session.scalars(
                select(Trick).where(Trick.id.in_(list(best.keys()) or [0]))
            )
        ).all()
    }

    items = [(log, tricks.get(log.trick_id)) for log in best.values()]
    # Минимальное сверху, максимальное снизу
    items.sort(key=lambda p: (p[0].calculated_points or 0.0, p[0].id))
    return last_workout, items


def _mult_label(multiplier) -> str:
    """Метка поправки качества, если она есть (multiplier != 1.0).
    Примеры: 0.9 -> '·штраф10%', 1.2 -> '·бонус20%'. Нет поправки — ''."""
    try:
        m = float(multiplier or 1.0)
    except (TypeError, ValueError):
        m = 1.0
    if abs(m - 1.0) < 1e-9:
        return ""
    pct = round((m - 1.0) * 100)
    return f"·{'бонус' if pct > 0 else 'штраф'}{abs(pct)}%"


def _format_autofill_text(workout: Workout, items) -> str:
    """Текст чек-бокса: только шапка с номером и датой. Перечень трюков
    отображается на кнопках клавиатуры, дублировать его в тексте не нужно."""
    date_str = (
        workout.date.astimezone(timezone.utc).strftime("%d.%m.%Y")
        if workout.date
        else "—"
    )
    return (
        f"Отметьте нужное из прошлой тренировки (№{workout.id} от {date_str}) "
        "и нажмите «➕ Добавить в тренировку»"
    )


def _build_autofill_kb(
    workout_id: int, student_id: int, items, mask: int = 0
) -> InlineKeyboardMarkup:
    """Инлайн-клавиатура: тумблеры-чекбоксы (✅/☐) + подтвердить/пропустить.

    Кнопки формируются в ПОРЯДКЕ items (по возрастанию очков), а не по словарю.
    Состояние отметок передается битовой маской mask: бит i == 1 -> items[i]
    отмечен. Благодаря этому выбор не зависит ни от FSM, ни от роли нажимающего
    (студент / тренер-студент / соло / тренер за спортсмена) — все пользуются
    одними и теми же кнопками.
    """
    builder = InlineKeyboardBuilder()
    for i, (log, trick) in enumerate(items):
        name = trick.name if trick else "Трюк"
        mark = "✅" if mask & (1 << i) else "☐"
        next_mask = mask ^ (1 << i)
        builder.row(
            InlineKeyboardButton(
                text=f"{mark} {name} ({log.cone_line or '80'}) - {log.quantity} {_mult_label(log.execution_multiplier)}".rstrip(),
                callback_data=AutofillAction(
                    action="toggle",
                    workout_id=workout_id,
                    student_id=student_id,
                    mask=next_mask,
                ).pack(),
            )
        )
    count = bin(mask).count("1")
    # Чекбокс-анимация: ✅ если действие «сработало» (всё выбрано / всё снято),
    # иначе пустой квадрат — как у обычных пунктов списка.
    full_mask = (1 << len(items)) - 1 if items else 0
    all_mark = "✅" if mask == full_mask else "☐"
    none_mark = "✅" if mask == 0 else "☐"
    # Ряд из двух кнопок: выбрать всё / снять всё
    builder.row(
        InlineKeyboardButton(
            text=f"{all_mark} Выбрать всё",
            callback_data=AutofillAction(
                action="all", workout_id=workout_id, student_id=student_id, mask=mask
            ).pack(),
        ),
        InlineKeyboardButton(
            text=f"{none_mark} Снять всё",
            callback_data=AutofillAction(
                action="none", workout_id=workout_id, student_id=student_id, mask=mask
            ).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text=f"➕ Добавить в тренировку ({count})",
            callback_data=AutofillAction(
                action="apply", workout_id=workout_id, student_id=student_id, mask=mask
            ).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="❌ Пропустить",
            callback_data=AutofillAction(
                action="skip", workout_id=workout_id, student_id=student_id, mask=mask
            ).pack(),
        )
    )
    return builder.as_markup()


# =====================================================================
# ЗАПИСЬ ВЫБОРА (FSM) И ВОССТАНОВЛЕНИЕ ИЗ БД
# =====================================================================


def _entry_from_items(workout_id: int, items) -> dict:
    """Данные автозаполнения: параметры подходов в детерминированном порядке
    (как в items). Порядок обязателен для расшифровки битовой маски кнопок."""
    return {
        "workout_id": workout_id,
        # Порядок сохраняем явно: [(trick_id, cone_line, quantity, multiplier), ...]
        "items": [
            [
                log.trick_id,
                log.cone_line or "80",
                log.quantity,
                log.execution_multiplier,
            ]
            for log, _t in items
        ],
    }


async def try_send_autofill_prompt(
    message_or_bot,
    chat_id: int,
    state: Optional[FSMContext],
    workout: Workout,
    student: User,
    session: AsyncSession,
) -> bool:
    """Показывает чек-бокс трюков прошлой тренировки, если он применим.

    Условия: есть последняя закрытая тренировка с одиночными трюками,
    в ТЕКУЩЕЙ тренировке у спортсмена еще нет ни одного лога.
    Параметр state оставлен для совместимости сигнатуры, но больше не нужен:
    состояние чек-бокса живет в самих кнопках (битовая маска), а не в FSM.
    Возвращает True, если приглашение отправлено.
    """
    # В текущей тренировке уже есть логи — автозаполнение не показываем
    existing = await session.scalar(
        select(TrickLog.id)
        .where(
            TrickLog.workout_id == workout.id,
            TrickLog.student_id == student.id,
        )
        .limit(1)
    )
    if existing:
        return False

    last_workout, items = await get_last_closed_tricks(session, student.id)
    if not last_workout or not items:
        return False

    text = _format_autofill_text(last_workout, items)
    kb = _build_autofill_kb(workout.id, student.id, items, mask=0)

    send = (
        message_or_bot.send_message if hasattr(message_or_bot, "send_message") else None
    )
    if send is not None:
        # Это объект Bot — методу нужен chat_id
        await message_or_bot.send_message(chat_id, text, reply_markup=kb)
    else:
        # Это объект Message — уже привязан к чату, chat_id не передается
        await message_or_bot.answer(text, reply_markup=kb)
    return True


async def _load_items(
    session: AsyncSession, workout_id: int, student_id: int
) -> Optional[list]:
    """Параметры подходов для чек-бокса (entry['items']) в детерминированном
    порядке get_last_closed_tricks. Порядок обязателен: по позиции в нем
    расшифровывается битовая маска кнопок.

    Никакого FSM: набор восстанавливается из БД детерминированно при любом
    нажатии (бот перезапускался, чек-бокс открывался из тренерского callback
    без FSM-контекста и т.д.) — поведение идентично для любой роли.
    """
    _workout, items = await get_last_closed_tricks(session, student_id)
    if not items:
        return None
    entry = _entry_from_items(workout_id, items)
    return entry["items"]


# =====================================================================
# ОБРАБОТКА ЧЕК-БОКСА
# =====================================================================


@router.callback_query(AutofillAction.filter(F.action == "toggle"))
async def autofill_toggle(
    callback: CallbackQuery,
    callback_data: AutofillAction,
    session: AsyncSession,
):
    """Переключение галочки напротив трюка.

    Новая маска уже закодирована в нажатой кнопке (mask = старая ^ бит пункта),
    поэтому просто перерисовываем клавиатуру с ней. FSM не используется —
    логика одинакова для студента, тренера-студента, соло и тренера."""
    items = await _load_items(
        session, callback_data.workout_id, callback_data.student_id
    )
    if not items:
        await callback.answer("Сессия истекла. Подключитесь заново.", show_alert=True)
        return

    # Имена трюков из БД — иначе после перерисовки все кнопки станут «Трюк»
    trick_ids = [it[0] for it in items]
    tricks = {
        t.id: t
        for t in (
            await session.scalars(select(Trick).where(Trick.id.in_(trick_ids or [0])))
        ).all()
    }
    # [(trick_id, cone_line, quantity, multiplier), ...] -> [(log, trick), ...]
    pairs = [
        (_StubLog(trick_id, cone_line, quantity, _mult), tricks.get(trick_id))
        for trick_id, cone_line, quantity, _mult in items
    ]
    kb = _build_autofill_kb(
        callback_data.workout_id,
        callback_data.student_id,
        pairs,
        mask=callback_data.mask,
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass
    await callback.answer()


class _StubLog:
    """Минимальный log-подобный объект для перерисовки кнопок тумблера."""

    def __init__(self, trick_id: int, cone_line, quantity, execution_multiplier=1.0):
        self.trick_id = trick_id
        self.cone_line = cone_line
        self.quantity = quantity
        self.execution_multiplier = execution_multiplier


@router.callback_query(AutofillAction.filter(F.action == "all"))
async def autofill_select_all(
    callback: CallbackQuery,
    callback_data: AutofillAction,
    session: AsyncSession,
):
    """Выбрать все трюки (маска из всех единиц)."""
    items = await _load_items(
        session, callback_data.workout_id, callback_data.student_id
    )
    if not items:
        await callback.answer("Сессия истекла. Подключитесь заново.", show_alert=True)
        return
    trick_ids = [it[0] for it in items]
    tricks = {
        t.id: t
        for t in (
            await session.scalars(select(Trick).where(Trick.id.in_(trick_ids or [0])))
        ).all()
    }
    pairs = [
        (_StubLog(trick_id, cone_line, quantity, _mult), tricks.get(trick_id))
        for trick_id, cone_line, quantity, _mult in items
    ]
    full_mask = (1 << len(items)) - 1
    kb = _build_autofill_kb(
        callback_data.workout_id,
        callback_data.student_id,
        pairs,
        mask=full_mask,
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass
    await callback.answer()


@router.callback_query(AutofillAction.filter(F.action == "none"))
async def autofill_clear_all(
    callback: CallbackQuery,
    callback_data: AutofillAction,
    session: AsyncSession,
):
    """Снять все отметки (маска = 0)."""
    items = await _load_items(
        session, callback_data.workout_id, callback_data.student_id
    )
    if not items:
        await callback.answer("Сессия истекла. Подключитесь заново.", show_alert=True)
        return
    trick_ids = [it[0] for it in items]
    tricks = {
        t.id: t
        for t in (
            await session.scalars(select(Trick).where(Trick.id.in_(trick_ids or [0])))
        ).all()
    }
    pairs = [
        (_StubLog(trick_id, cone_line, quantity, _mult), tricks.get(trick_id))
        for trick_id, cone_line, quantity, _mult in items
    ]
    kb = _build_autofill_kb(
        callback_data.workout_id,
        callback_data.student_id,
        pairs,
        mask=0,
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass
    await callback.answer()


@router.callback_query(AutofillAction.filter(F.action.in_({"apply", "skip"})))
async def autofill_apply_or_skip(
    callback: CallbackQuery,
    callback_data: AutofillAction,
    session: AsyncSession,
):
    """Подтверждение выбора (создание логов) или пропуск."""
    workout = await session.get(Workout, callback_data.workout_id)
    student = await session.get(User, callback_data.student_id)

    # Меню/карточка для показа после закрытия чек-бокса:
    # нажимает тренер (не сам спортсмен) — показываем карточку спортсмена
    is_coach_view = (
        bool(
            callback.from_user
            and student
            and callback.from_user.id != student.telegram_id
        )
        if student
        else False
    )

    if not workout or not student:
        await callback.answer("Тренировка не найдена.", show_alert=True)
        return

    if callback_data.action == "skip":
        try:
            await callback.message.edit_text("⏭ Автозаполнение пропущено.")
        except Exception:
            pass
        await _finish(callback, workout, student, is_coach_view, session)
        return

    raw_items = await _load_items(
        session, callback_data.workout_id, callback_data.student_id
    )
    if not raw_items:
        try:
            await callback.message.edit_text("⏭ Автозаполнение недоступно.")
        except Exception:
            pass
        await _finish(callback, workout, student, is_coach_view, session)
        return

    mask = int(callback_data.mask or 0)
    # Ничего не выбрано — сценарий НЕ завершаем, предлагаем сделать выбор
    if callback_data.action == "apply" and mask == 0:
        await callback.answer(
            "Выберите хотя бы один трюк или нажмите «Пропустить»", show_alert=True
        )
        return
    by_student = bool(
        callback.from_user
        and student.telegram_id
        and callback.from_user.id == student.telegram_id
    )
    created = 0
    for i, (trick_id, cone_line, quantity, execution_multiplier) in enumerate(
        raw_items
    ):
        if not mask & (1 << i):
            continue
        trick = await session.get(Trick, trick_id)
        if not trick:
            continue
        # Очки/EXP пересчитываем актуальным калькулятором, параметры подхода —
        # из последней попытки (quantity, cone_line, execution_multiplier)
        calc_points, calc_xp = await calculate_single_trick(
            trick=trick,
            cone_line=cone_line,
            quantity=quantity,
            execution_multiplier=execution_multiplier,
            skater_level=student.level,
            db_session=session,
        )
        # needs_review: трюк «отправлен самим учеником» на ЧУЖОЙ тренировке
        # ждет подтверждения тренера; на соло-тренировке и при добавлении
        # тренером — сразу в зачет.
        needs_review = by_student and not bool(workout.is_solo)
        session.add(
            TrickLog(
                workout_id=workout.id,
                student_id=student.id,
                trick_id=trick.id,
                cone_line=cone_line,
                quantity=quantity,
                execution_multiplier=execution_multiplier,
                calculated_points=calc_points,
                calculated_xp=calc_xp,
                needs_review=needs_review,
            )
        )
        created += 1

    await session.commit()

    if created:
        note = ""
        if by_student and not workout.is_solo:
            note = "\n⏳ Трюки ждут подтверждения тренером."
        text = f"✅ Из прошлой тренировки перенесено: {created} трюк(ов).{note}"
    else:
        text = "⏭ Автозаполнение пропущено."
    try:
        await callback.message.edit_text(text)
    except Exception:
        pass

    await _finish(callback, workout, student, is_coach_view, session)


async def _finish(
    callback: CallbackQuery,
    workout: Workout,
    student: User,
    is_coach_view: bool,
    session: AsyncSession,
):
    """После закрытия чек-бокса показываем стандартное меню.

    Тренер — карточку спортсмена (очки, зачеты, «Добавить трюк»),
    спортсмен — обычное тренировочное меню («Отправить трюк» и т.д.).
    """
    if is_coach_view:
        from keyboards.coach_kb import WorkoutAction
        from handlers.coach.helpers import show_skater_card_or_main_list

        # Хелпер работает с CallbackQuery (использует callback.message.edit_text
        # с fallback на .answer внутри себя) — передаем callback как есть
        await show_skater_card_or_main_list(
            callback,
            WorkoutAction(
                action="select_skater",
                workout_id=workout.id,
                student_id=student.id,
            ),
            session,
        )
    else:
        from keyboards.skater_kb import get_student_training_menu

        await callback.message.answer(
            "🛼 Тренировка продолжается!",
            reply_markup=get_student_training_menu(is_solo=bool(workout.is_solo)),
        )
