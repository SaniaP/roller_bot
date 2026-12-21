# services/community_rules.py
#
# Правила сообщества и запросы к БД, общие для бота и отчётов.
# Перенесено из scripts/community_rating.py и scripts/community_rating_detail.py.

import os
import sys
from datetime import date

from sqlalchemy import select, func, or_, and_

# --- Поиск корня проекта (где лежит models.py) -------------------------------
# Нужно, чтобы импорт работал и из main.py, и из скриптов, и из тестов.
_here = os.path.dirname(os.path.abspath(__file__))
_root = _here
while _root != os.path.dirname(_root):
    if os.path.exists(os.path.join(_root, "models.py")):
        break
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)
os.chdir(_root)

from models import (  # noqa: E402
    STATUS_CLOSED,
    User,
    Workout,
    WorkoutRegistration,
    CoachStudent,
    CommunityCoach,
)


# =====================================================
# ПРАВИЛА СООБЩЕСТВА
# =====================================================

COMMUNITY_ID = 1

MIN_WORKOUTS = 3

AGE_KIDS = "Дети до8"
AGE_TEENS = "8-17"
AGE_ADULTS = "18+"

# Человекочитаемые названия категорий (для отчётов, Excel и т.п.).
# ВАЖНО: это отдельный маппинг, ключи AGE_* он НЕ заменяет.
AGE_LABELS = {
    AGE_KIDS:   "5-7",
    AGE_TEENS:  "8-17",
    AGE_ADULTS: "18+",
}

# Пользователи, которых нужно исключить из рейтинга (по id).
EXCLUDE_USER_IDS = {58}

# Исключать пользователей с ролью coach (тренеров), выступающих в рейтинге.
EXCLUDE_COACH_ROLE = True


# =====================================================
# ФУНКЦИИ
# =====================================================

def exact_age(birth_date: date | None) -> int | None:
    if birth_date is None:
        return None
    today = date.today()
    return today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )


def age_bucket(birth_date: date | None) -> str:
    age = exact_age(birth_date)
    if age is None:
        return None
    if age < 8:
        return AGE_KIDS
    if age <= 17:
        return AGE_TEENS
    return AGE_ADULTS


async def _community_students(session) -> list[User]:
    """Участники рейтинга сообщества (аналог RATING_SCOPE_COMMUNITY)."""
    coach_ids = (
        await session.execute(
            select(CommunityCoach.coach_id).where(
                CommunityCoach.community_id == COMMUNITY_ID
            )
        )
    ).scalars().all()

    student_ids = (
        await session.execute(
            select(CoachStudent.student_id).where(
                CoachStudent.coach_id.in_(coach_ids or [0])
            )
        )
    ).scalars().all()

    athlete_coach_ids = (
        await session.execute(
            select(User.id).where(
                User.role == "coach",
                User.athlete_community_id == COMMUNITY_ID,
            )
        )
    ).scalars().all()

    ids = list(set(student_ids) | set(athlete_coach_ids))
    if not ids:
        return []

    students = (
        await session.execute(
            select(User).where(
                User.id.in_(ids),
                User.is_approved.is_(True),
                User.is_solo.is_(False),
                or_(
                    and_(User.role == "student"),
                    and_(
                        User.role == "coach",
                        User.athlete_community_id == COMMUNITY_ID,
                    ),
                ),
            )
        )
    ).scalars().all()
    return students


async def _aggregates(session, student_ids: list[int]):
    """Возвращает (best_points_map, workout_count_map) по списку студентов."""
    if not student_ids:
        return {}, {}

    bp_rows = await session.execute(
        select(
            WorkoutRegistration.student_id,
            func.max(WorkoutRegistration.training_points),
        )
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id.in_(student_ids),
            Workout.status == STATUS_CLOSED,
            or_(
                Workout.is_solo.is_(False),
                Workout.community_id.is_not(None),
            ),
        )
        .group_by(WorkoutRegistration.student_id)
    )
    best_points = {sid: pts for sid, pts in bp_rows.all()}

    wc_rows = await session.execute(
        select(
            WorkoutRegistration.student_id,
            func.count(),
        )
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id.in_(student_ids),
            Workout.status == STATUS_CLOSED,
        )
        .group_by(WorkoutRegistration.student_id)
    )
    workout_count = {sid: int(cnt) for sid, cnt in wc_rows.all()}

    return best_points, workout_count


def _sort_key(item, sort_mode: str):
    st, bp, wc = item
    if sort_mode == "score":
        # по очкам (BS), без результата — в конец
        return (bp is not None, bp if bp is not None else float("-inf"))
    # по опыту (уровень, xp)
    return (st.level, st.xp)


__all__ = [
    "COMMUNITY_ID",
    "MIN_WORKOUTS",
    "AGE_KIDS",
    "AGE_TEENS",
    "AGE_ADULTS",
    "AGE_LABELS",
    "EXCLUDE_USER_IDS",
    "EXCLUDE_COACH_ROLE",
    "exact_age",
    "age_bucket",
    "_community_students",
    "_aggregates",
    "_sort_key",
]