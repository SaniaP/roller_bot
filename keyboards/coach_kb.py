from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData
from typing import Optional
from models import User, Trick, TrickLog
from handlers.track_state import build_cone_row


# --- Фабрики Callback Data для безопасной передачи параметров ---
class WorkoutAction(CallbackData, prefix="wrk"):
    action: str  # "start_session", "add_skater_to_w", "select_skater", "finish_workout"
    workout_id: Optional[int] = None
    student_id: Optional[int] = None


class TrickAction(CallbackData, prefix="trck"):
    action: str  # "choose_cat", "choose_trick", "log_trick", "delete_log", "cancel_input", "coneset"
    workout_id: int
    student_id: int
    category: Optional[str] = None
    trick_id: Optional[int] = None
    log_id: Optional[int] = None
    # Кто инициирует ввод трюка: False — тренер, True — ученик (самостоятельно)
    by_student: bool = False
    # Дорожка конусов для action="coneset" ("50" | "80" | "120")
    line: Optional[str] = None


class ComboAction(CallbackData, prefix="cmb"):
    action: str  # "combo_start", "combo_add", "combo_save", "combo_cancel", "combo_cat", "combo_pick", "combo_back"
    workout_id: int
    student_id: int
    category: Optional[str] = None
    trick_id: Optional[int] = None


class HandbookAction(CallbackData, prefix="hb"):
    action: str  # "hb_cat", "hb_trick", "hb_back"
    category: Optional[str] = None
    trick_id: Optional[int] = None


class ReviewAction(CallbackData, prefix="rev"):
    action: str  # "rv_student" (карточка ученика), "rv_confirm_log", "rv_confirm_all_student", "rv_confirm_all", "rv_back"
    workout_id: int
    student_id: Optional[int] = None
    log_id: Optional[int] = None


def get_coach_main_menu_sync(
    has_active_workout: bool, athlete_mode: bool = False
) -> ReplyKeyboardMarkup:
    """Главное меню тренера. Кнопка тренировки зависит от наличия активной
    тренировки в БД. При athlete_mode=True (тренер выступает как спортсмен
    за комьюнити) рядом с тренировкой появляется кнопка «🏂 Меню спортсмена»."""
    builder = ReplyKeyboardBuilder()
    workout_btn_text = (
        "🏋️ Продолжить тренировку" if has_active_workout else "🏋️ Начать тренировку"
    )
    if athlete_mode:
        builder.row(
            KeyboardButton(text=workout_btn_text),
            KeyboardButton(text="🤸 Меню спортсмена"),
        )
    else:
        builder.row(KeyboardButton(text=workout_btn_text))
    builder.row(
        KeyboardButton(text="👥 Мои ученики"),
        KeyboardButton(text="📚 Справочник трюков"),
    )
    builder.row(
        KeyboardButton(text="📊 Статистика"),
        KeyboardButton(text="🏆 Рейтинг"),
    )
    return builder.as_markup(resize_keyboard=True)


def get_students_cancel_kb() -> ReplyKeyboardMarkup:
    """Reply-клавиатура для FSM-сценариев управления учениками:
    только кнопка отмены (сами сценарии живут в handlers/coach/students.py)."""
    return get_cancel_keyboard()


def get_cancel_keyboard() -> ReplyKeyboardMarkup:
    """Универсальная кнопка отмены для выхода из любого пошагового режима FSM"""
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="❌ Отмена"))
    return builder.as_markup(resize_keyboard=True)


# --- Новые Инлайн-клавиатуры для ведения тренировки тренером ---
REVIEW_BTN_TEXT = "🔔 Проверить тренировки учеников"


def get_active_workout_kb(
    workout_id: int, current_students: list[User]
) -> InlineKeyboardMarkup:
    """Экран: Идет тренировка. Позволяет добавлять учеников и переходить в их карточки"""
    builder = InlineKeyboardBuilder()

    # Кнопка добавления спортсмена в текущую сессию
    builder.button(
        text="➕ Добавить ученика в тренировку",
        callback_data=WorkoutAction(action="add_skater_to_w", workout_id=workout_id),
    )

    # Кнопки для каждого добавленного спортсмена
    for student in current_students:
        builder.button(
            text=f"🏃‍♂️ {student.full_name}",
            callback_data=WorkoutAction(
                action="select_skater", workout_id=workout_id, student_id=student.id
            ),
        )

    builder.button(
        text="🔔 Проверить тренировки учеников",
        callback_data=WorkoutAction(action="review_workout", workout_id=workout_id),
    )
    builder.button(
        text="🏁 Завершить тренировку и посчитать итоги",
        callback_data=WorkoutAction(action="finish_workout", workout_id=workout_id),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_skater_workout_card_kb(
    workout_id: int, student_id: int, logs: list[TrickLog]
) -> InlineKeyboardMarkup:
    """Последний ярус: Карточка управления трюками конкретного спортсмена"""
    builder = InlineKeyboardBuilder()

    builder.button(
        text="➕ Добавить трюк спортсмену",
        callback_data=TrickAction(
            action="choose_cat", workout_id=workout_id, student_id=student_id
        ),
    )
    builder.button(
        text="🧩 Добавить связку",
        callback_data=ComboAction(
            action="combo_start", workout_id=workout_id, student_id=student_id
        ),
    )

    # Если трюки уже внесены, выводим кнопку удаления последнего или редактирования
    if logs:
        builder.button(
            text="🗑 Отменить последний трюк",
            callback_data=TrickAction(
                action="delete_log",
                workout_id=workout_id,
                student_id=student_id,
                log_id=logs[-1].id,
            ),
        )

    builder.button(
        text="⬅️ Назад к списку тренировки",
        callback_data=WorkoutAction(action="select_skater", workout_id=workout_id),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_categories_kb(
    workout_id: int,
    student_id: int,
    categories: list[str],
    by_student: bool = False,
    cone_line: str = None,
) -> InlineKeyboardMarkup:
    """Выбор категории трюка (тренер и ученик — единый поток).

    by_student=False — callback'и для тренера; True — для ученика.
    cone_line — если задан, добавляется ряд переключения дорожки.
    """
    builder = InlineKeyboardBuilder()
    # Сначала выбор дорожки, под ним — категории
    if cone_line is not None:
        for text, cb in build_cone_row(
            cone_line,
            TrickAction(
                action="coneset",
                workout_id=workout_id,
                student_id=student_id,
                by_student=by_student,
                line="{line}",
            ).pack(),
        ):
            builder.button(text=text, callback_data=cb)
    for cat in categories:
        builder.button(
            text=str(cat).capitalize(),
            callback_data=TrickAction(
                action="choose_trick",
                workout_id=workout_id,
                student_id=student_id,
                category=cat,
                by_student=by_student,
            ),
        )
    builder.button(
        text="❌ Отмена",
        callback_data=TrickAction(
            action="cancel_input",
            workout_id=workout_id,
            student_id=student_id,
            by_student=by_student,
        ),
    )
    builder.adjust(3 if cone_line is not None else 2)
    return builder.as_markup()


def get_tricks_by_cat_kb(
    workout_id: int,
    student_id: int,
    tricks: list[Trick],
    by_student: bool = False,
) -> InlineKeyboardMarkup:
    """Выбор конкретного трюка из выбранной категории (тренер и ученик)."""
    builder = InlineKeyboardBuilder()
    for trick in tricks:
        builder.button(
            text=f"{trick.name} ({trick.base_tech_points:.0f})",
            callback_data=TrickAction(
                action="log_trick",
                workout_id=workout_id,
                student_id=student_id,
                trick_id=trick.id,
                by_student=by_student,
            ),
        )
    builder.button(
        text="⬅️ К категориям",
        callback_data=TrickAction(
            action="choose_cat",
            workout_id=workout_id,
            student_id=student_id,
            by_student=by_student,
        ),
    )
    builder.button(
        text="❌ Отмена",
        callback_data=TrickAction(
            action="cancel_input",
            workout_id=workout_id,
            student_id=student_id,
            by_student=by_student,
        ),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_cones_input_kb(
    workout_id: int, student_id: int, by_student: bool = False
) -> InlineKeyboardMarkup:
    """Кнопка отмены на экране ввода количества конусов (тренер и ученик)."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✖️ Отмена",
        callback_data=TrickAction(
            action="cancel_input",
            workout_id=workout_id,
            student_id=student_id,
            by_student=by_student,
        ),
    )
    return builder.as_markup()


def get_track_coeff_kb() -> InlineKeyboardMarkup:
    """Выбор размера дорожки конусов"""
    builder = InlineKeyboardBuilder()
    builder.button(text="50 см", callback_data="cone_50")
    builder.button(text="80 см", callback_data="cone_80")
    builder.button(text="120 см", callback_data="cone_120")
    builder.adjust(3)
    return builder.as_markup()


def get_review_students_kb(
    workout_id: int, students: list[User]
) -> InlineKeyboardMarkup:
    """Экран проверки: список самостоятельных спортсменов, ждущих подтверждения"""
    builder = InlineKeyboardBuilder()
    for st in students:
        builder.button(
            text=f"🧍 {st.full_name}",
            callback_data=ReviewAction(
                action="rv_student", workout_id=workout_id, student_id=st.id
            ),
        )
    builder.button(
        text="✅ Подтвердить всех",
        callback_data=ReviewAction(action="rv_confirm_all", workout_id=workout_id),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_review_student_card_kb(
    workout_id: int,
    student_id: int,
    items: list[dict],
    tricks: dict[int, "Trick"],
) -> InlineKeyboardMarkup:
    """Карточка самостоятельного ученика.
    items — результат _group_logs_by_combo: связки и одиночные трюки.
    Связка подтверждается целиком одной поправкой, одиночный трюк — отдельно."""
    builder = InlineKeyboardBuilder()
    for item in items:
        if item["type"] == "combo":
            steps = item["logs"]
            names = [
                tricks.get(s.trick_id).name if tricks.get(s.trick_id) else "?"
                for s in steps
            ]
            text = "🧩 Связка: " + " → ".join(names)
            builder.button(
                text=text,
                callback_data=ReviewAction(
                    action="rv_edit_combo",
                    workout_id=workout_id,
                    student_id=student_id,
                    log_id=steps[0].id,
                ),
            )
        else:
            log = item["log"]
            trick = tricks.get(log.trick_id)
            trick_name = trick.name if trick else "Трюк"
            builder.button(
                text=f"🎯 {trick_name} ({log.cone_line} см, {log.quantity} кон.)",
                callback_data=ReviewAction(
                    action="rv_edit_log",
                    workout_id=workout_id,
                    student_id=student_id,
                    log_id=log.id,
                ),
            )
    builder.button(
        text="✅ Подтвердить все",
        callback_data=ReviewAction(
            action="rv_confirm_all_student",
            workout_id=workout_id,
            student_id=student_id,
        ),
    )
    builder.button(
        text="⬅️ К списку учеников",
        callback_data=ReviewAction(action="rv_back", workout_id=workout_id),
    )
    builder.adjust(1)
    return builder.as_markup()


def get_approve_user_kb(
    student_tg_id: int, coach_id: Optional[int] = None
) -> InlineKeyboardMarkup:
    """Кнопки для тренера, чтобы одобрить или отклонить заявку ученика.
    coach_id — кто одобряет (для создания связи CoachStudent при мульти-тренерстве)."""
    builder = InlineKeyboardBuilder()

    suffix = f":{coach_id}" if coach_id else ":none"
    # В callback_data зашиваем ID студента и тренера, чтобы хэндлер знал, кого одобрять
    builder.button(text="✅ Одобрить", callback_data=f"approve_user:{student_tg_id}{suffix}")
    builder.button(text="❌ Отклонить", callback_data=f"reject_user:{student_tg_id}{suffix}")

    builder.adjust(2)  # Располагаем кнопки в один ряд (две колонки)
    return builder.as_markup()
