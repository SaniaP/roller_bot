"""Общие хелперы для хендлеров тренера."""

import secrets
import re
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from aiogram.types import CallbackQuery

from models import (
    User,
    Workout,
    WorkoutRegistration,
    Trick,
    TrickLog,
    STATUS_ACTIVE,
    CoachStudent,
)
from keyboards.coach_kb import (
    get_coach_main_menu_sync,
    get_skater_workout_card_kb,
    get_active_workout_kb,
    WorkoutAction,
)


async def get_active_workout(
    session: AsyncSession, coach_id: int | None = None
) -> Workout | None:
    """Возвращает активную тренировку (status='active'), если она есть.
    coach_id задан — только активная тренировка этого тренера (изоляция
    параллельных тренировок нескольких тренеров). coach_id is None —
    активная соло-тренировка пользователя (is_solo=True)."""
    stmt = select(Workout).where(Workout.status == STATUS_ACTIVE)
    if coach_id is not None:
        stmt = stmt.where(Workout.coach_id == coach_id)
    else:
        stmt = stmt.where(Workout.is_solo.is_(True))
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


async def get_coach_menu_for(session: AsyncSession, coach_id: int):
    """Возвращает главное меню тренера с учётом наличия ЕГО активной тренировки
    и режима спортсмена (athlete_community_id заполнен)"""
    active_w = await get_active_workout(session, coach_id=coach_id)
    coach = await session.get(User, coach_id)
    return get_coach_main_menu_sync(
        has_active_workout=active_w is not None,
        athlete_mode=bool(coach and coach.athlete_community_id is not None),
    )


async def get_coach_menu_for_tg(session: AsyncSession, telegram_id: int):
    """Меню тренера по его telegram_id (удобно в хэндлерах callback'ов)."""
    coach = (
        await session.execute(select(User).where(User.telegram_id == telegram_id))
    ).scalar_one_or_none()
    if not coach:
        return get_coach_main_menu_sync(has_active_workout=False)
    return await get_coach_menu_for(session, coach.id)


async def get_workout_students(session: AsyncSession, workout_id: int) -> list[User]:
    """Список спортсменов, зарегистрированных на тренировку"""
    regs = (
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
    students = []
    for r in regs:
        st = await session.get(User, r.student_id)
        if st:
            students.append(st)
    return students


async def get_coach_students(session: AsyncSession, coach_id: int) -> list[User]:
    """Список учеников конкретного тренера (через CoachStudent)"""
    links = (
        (
            await session.execute(
                select(CoachStudent).where(CoachStudent.coach_id == coach_id)
            )
        )
        .scalars()
        .all()
    )
    students = []
    for link in links:
        st = await session.get(User, link.student_id)
        if st and st.role == "student":
            students.append(st)
    return students


async def get_trick_categories(session: AsyncSession) -> list[str]:
    """Все категории трюков из справочника"""
    return list(
        (await session.execute(select(Trick.category).distinct())).scalars().all()
    )


def generate_workout_pin() -> str:
    """Генерация 4-значного PIN-кода (криптостойкий ГСЧ)"""
    return f"{secrets.randbelow(9000) + 1000}"


def percentage_to_multiplier(pct: int) -> float:
    """Переводит процент поправки в множитель качества: -10 -> 0.9, +20 -> 1.2"""
    return max(0.0, 1.0 + pct / 100.0)


def level_progress_percent(
    current_xp: int, prev_required_xp: int, next_required_xp: int
) -> float:
    """Процент прогресса до следующего уровня.

    required_xp в level_experience — СУММАРНЫЙ опыт, нужный для достижения уровня.
    Прогресс внутри уровня считается от порога текущего уровня:
      (xp - required_xp[текущий]) / (required_xp[следующий] - required_xp[текущий]) * 100
    """
    span = next_required_xp - prev_required_xp
    if span <= 0:
        return 100.0
    gained = current_xp - prev_required_xp
    return max(0.0, min(100.0, gained / span * 100))


def draw_progress_bar(
    percent: float, length: int = 10, filled: str = "█", empty: str = "░"
) -> str:
    """Рисует текстовый прогресс-бар: draw_progress_bar(45) -> '████▒░░░░░ 45%'.
    percent от 0 до 100, length — количество сегментов бара"""
    percent = max(0.0, min(100.0, percent))
    filled_count = round(length * percent / 100)
    empty_count = length - filled_count
    bar = filled * filled_count + empty * empty_count
    return f"{bar} {percent:.0f}%"


def parse_quantity_input(text: str):
    """Парсит ввод количества конусов вида '8' / '8,-10' / '11,+20'.
    Возвращает (quantity, percentage_mod | None) или None при неверном формате."""
    match = re.match(r"^(\d+)(?:,([+-]?\d+))?$", text)
    if not match:
        return None
    quantity = int(match.group(1))
    if quantity <= 0:
        # Ноль и отрицательные числа запрещены: количество конусов >= 1
        return None
    return quantity, match.group(2)


def format_accuracy_text(percentage_mod: str | None) -> str:
    """Формирует человекочитаемую подпись поправки: '-10' -> '-10%', '20' -> '+20%'"""
    if not percentage_mod:
        return "без изменений"
    if not percentage_mod.startswith(("-", "+")):
        return f"+{percentage_mod}%"
    return f"{percentage_mod}%"


def new_workout_now(coach_id: int | None = None, is_solo: bool = False) -> Workout:
    """Создает объект новой активной тренировки с PIN-кодом.
    Для соло-тренировки — без PIN и без тренера."""
    return Workout(
        date=datetime.now(),
        status=STATUS_ACTIVE,
        pin_code=None if is_solo else generate_workout_pin(),
        coach_id=coach_id,
        is_solo=is_solo,
    )


async def show_skater_card_or_main_list(
    callback: CallbackQuery, callback_data: WorkoutAction, session: AsyncSession
):
    """Ярус карточки спортсмена: показывает текущий лвл, опыт и предварительный балл.

    Живет в helpers (а не в workout.py), чтобы другие модули (trick_flow,
    combo_builder) могли импортировать ее напрямую без циклических импортов.
    Если исходное сообщение удалено (поток «delete + answer» при вводе конусов),
    edit_text падает — тогда карточка печатается новым сообщением внизу чата.
    """
    workout_id = callback_data.workout_id
    student_id = callback_data.student_id

    # Если student_id пустой — возвращаемся к главному списку тренировки
    if not student_id:
        current_students = await get_workout_students(session, workout_id)
        await callback.message.edit_text(
            "🏋️‍♂️ <b>ИДЕТ ТРЕНИРОВКА</b>\n\nСписок спортсменов на занятии:",
            reply_markup=get_active_workout_kb(workout_id, current_students),
        )
        return

    # Если передан student_id — проверяем/создаем регистрацию на тренировку
    reg = (
        await session.execute(
            select(WorkoutRegistration).where(
                WorkoutRegistration.workout_id == workout_id,
                WorkoutRegistration.student_id == student_id,
            )
        )
    ).scalar_one_or_none()

    if not reg:
        reg = WorkoutRegistration(workout_id=workout_id, student_id=student_id)
        session.add(reg)
        await session.commit()

        # Автозаполнение: только что добавленному спортсмену предлагаем
        # чек-бокс трюков из его последней закрытой тренировки
        from handlers.coach.autofill import try_send_autofill_prompt

        workout = await session.get(Workout, workout_id)
        student_new = await session.get(User, student_id)
        if workout and student_new:
            try:
                await try_send_autofill_prompt(
                    callback.bot,
                    callback.message.chat.id,
                    None,  # FSM-контекст недоступен в callback — восстановим из БД
                    workout,
                    student_new,
                    session,
                )
            except Exception as e:
                import logging

                logging.getLogger(__name__).warning(
                    f"Не удалось показать автозаполнение: {e}"
                )

    student = await session.get(User, student_id)

    # Тянем все логи трюков этого ученика за текущую сессию (+ трюки для названий)
    logs = (
        (
            await session.execute(
                select(TrickLog).where(
                    TrickLog.workout_id == workout_id, TrickLog.student_id == student_id
                )
            )
        )
        .scalars()
        .all()
    )

    tricks = {
        t.id: t
        for t in (
            await session.scalars(
                select(Trick).where(Trick.id.in_([l.trick_id for l in logs] or [0]))
            )
        ).all()
    }

    # --- Шапка: имя + ранг (без «текущий опыт»)
    lines = [
        f"👤 <b>{student.full_name}</b>",
        f"🎮 <b>Ранг:</b> {student.title} (Уровень: {student.level})",
    ]

    # Активная карточка использует тот же единый калькулятор, что и финализация.
    from calculator import calculate_workout_result

    pairs = [(log, tricks.get(log.trick_id)) for log in logs]
    result = await calculate_workout_result(logs, student, session)
    log_results = result.get("logs", {})
    combo_results = {item["combo_id"]: item for item in result.get("combos", [])}

    combos: dict[str, list[tuple]] = {}
    singles: list[tuple] = []
    for log, trick in pairs:
        if log.combo_id and log.combo_id != "-":
            combos.setdefault(str(log.combo_id), []).append((log, trick))
        else:
            singles.append((log, trick))

    if combos:
        lines.append("")
        for cid, steps in combos.items():
            steps.sort(key=lambda p: (p[0].combo_step or 0, p[0].id))
            names = " → ".join(t.name if t else "?" for _log, t in steps)
            combo = combo_results.get(cid, {})
            marks = (" 🏅" if combo.get("sport_selected") else "") + (
                "✨" if combo.get("xp_selected") else ""
            )
            combo_points = float(combo.get("final_points", 0.0))
            combo_xp = int(combo.get("final_xp", 0))
            sport_ratio = float(combo.get("sport_ratio", 1.0))
            xp_ratio = float(combo.get("xp_ratio", 1.0))
            notes_set: list[str] = []
            if sport_ratio < 1.0:
                notes_set.append(f"-{round((1.0 - sport_ratio) * 100)}% 🔁")
            if xp_ratio < 1.0:
                xp_note = f"-{round((1.0 - xp_ratio) * 100)}% 🔁"
                if xp_note not in notes_set:
                    notes_set.append(xp_note)
            note_text = f" ({' '.join(notes_set)})" if notes_set else ""
            lines.append(
                f"🧩 Связка: {names} — {combo_points:.1f} очков, "
                f"+{combo_xp} EXP{note_text}{marks}"
            )

    if singles:
        lines.append("")
        for log, trick in singles:
            name = trick.name if trick else "Трюк"
            details = log_results.get(str(log.id), {})
            marks = (" 🏅" if details.get("sport_selected") else "") + (
                "✨" if details.get("xp_selected") else ""
            )
            xp_value = int(details.get("xp_final", log.calculated_xp or 0))
            ratio = details.get("xp_ratio")
            tier_mult = details.get("xp_tier_multiplier")
            # 🔁 — повторение (xp_ratio), ⚠️ — ограничение опыта по tier
            if ratio is not None and float(ratio) < 1.0:
                name += " 🔁"
            elif tier_mult is not None and float(tier_mult) < 1.0:
                name += " ⚠️"
            lines.append(f"• {name}{marks}")
            mult_note = ""
            if (
                log.execution_multiplier is not None
                and float(log.execution_multiplier) != 1.0
            ):
                m = float(log.execution_multiplier)
                if m < 1.0:
                    mult_note = f" • (-{round((1.0 - m) * 100)}%)"
                else:
                    mult_note = f" • (+{round((m - 1.0) * 100)}%)"
            lines.append(
                f"{log.quantity} кон. ({log.cone_line})"
                f"{mult_note} — "
                f"{log.calculated_points:.1f} очк. | +{xp_value} EXP"
            )

    categories = result["categories"]
    sport = result["sport"]
    xp = result["xp"]

    def _chk(done, total):
        return "✅" if done >= total else "⚠️"

    lines.append("")
    lines.append("Предварительно:")
    pts_line = f"🏅 {result['training_points']:.2f}"
    if categories["points_penalty"]:
        pts_line += f" (- штраф {categories['points_penalty']:.1f})"
    lines.append(
        f"{pts_line} | ✨ +{result['training_xp']} EXP\n"
        f"Зачет: ✨ {xp['used']}/{xp['limit']} {_chk(xp['used'], xp['limit'])} • "
        f"🏅 {sport['used']}/8 {_chk(sport['used'], 8)} • "
        f"Кат: {categories['count']}/{categories['required']} "
        f"{_chk(categories['count'], categories['required'])}"
    )

    density = sport.get("density_bonus") or {}
    top8_bonus = float((density.get("top8") or {}).get("bonus_points") or 0.0)
    tail_bonus = float((density.get("tail") or {}).get("bonus_points") or 0.0)
    bonus_parts = []
    if top8_bonus > 0:
        bonus_parts.append(f"+{top8_bonus:.2f} за плотность")
    if tail_bonus > 0:
        bonus_parts.append(f"+{tail_bonus:.2f} за глубину")
    if bonus_parts:
        lines.append("Детализация очков:")
        lines.append(", ".join(bonus_parts))

    card_text = "\n".join(lines)

    try:
        await callback.message.edit_text(
            text=card_text,
            reply_markup=get_skater_workout_card_kb(workout_id, student_id, list(logs)),
        )
    except Exception:
        # Сообщение могло быть удалено (например, после «delete + answer»
        # в потоке ввода конусов) или не подлежать редактированию.
        # Печатаем карточку новым сообщением внизу чата.
        await callback.message.answer(
            text=card_text,
            reply_markup=get_skater_workout_card_kb(workout_id, student_id, list(logs)),
        )
