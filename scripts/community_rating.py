import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
_root = _here
while _root != os.path.dirname(_root):
    if os.path.exists(os.path.join(_root, "models.py")):
        break
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)
os.chdir(_root)

import asyncio
from datetime import date
from html import escape
from sqlalchemy import select, func, or_, and_

from database import async_session
from models import (
    STATUS_CLOSED,
    User,
    Workout,
    WorkoutRegistration,
    CoachStudent,
    CommunityCoach,
    LevelExperience,
)
from handlers.coach.helpers import level_progress_percent, draw_progress_bar

COMMUNITY_ID = 1

MIN_WORKOUTS = 3

AGE_KIDS = "Дети до8"
AGE_TEENS = "8-17"
AGE_ADULTS = "18+"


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


def _bucket_lines(grp, sort_mode: str, level_requirements: dict) -> list[str]:
    """Готовит строки рейтинга для группы в заданном порядке сортировки."""
    sorted_grp = sorted(grp, key=lambda it: _sort_key(it, sort_mode), reverse=True)
    lines = []
    for i, (st, bp, wc) in enumerate(sorted_grp, start=1):
        bp_str = f"{bp:.1f}" if bp is not None else "—"
        next_reqs = level_requirements.get(st.level + 1)
        if next_reqs:
            cur_reqs = level_requirements.get(st.level)
            prev_xp = cur_reqs.required_xp if cur_reqs else 0
            percent = level_progress_percent(
                st.xp, prev_xp, next_reqs.required_xp
            )
            bar = draw_progress_bar(percent)
        else:
            bar = "🏆 Максимальный уровень достигнут!"
        safe_name = escape(st.full_name or "Спортсмен")
        lines.append(
            f"{i}. 👤 <b>{safe_name}</b> - {st.level} LVL, BS : {bp_str}, "
            f"тренировок: {wc}"
        )
        lines.append(f"   {bar}")
    return lines


def _header(sort_mode: str) -> str:
    title = "по опыту" if sort_mode == "exp" else "по очкам"
    return f"📈 <b>Рейтинг</b> ({title} • сообщество №{COMMUNITY_ID})"


async def main():
    async with async_session() as session:
        students = await _community_students(session)
        student_ids = [st.id for st in students]

        best_points, workout_count = await _aggregates(session, student_ids)

        # Исключаем игроков с количеством тренировок < MIN_WORKOUTS
        students = [
            st for st in students
            if workout_count.get(st.id, 0) >= MIN_WORKOUTS
        ]
        student_ids = [st.id for st in students]

        required_levels = {
            level
            for st in students
            for level in (st.level, st.level + 1)
        }
        level_rows = await session.execute(
            select(LevelExperience).where(LevelExperience.level.in_(required_levels))
        )
        level_requirements = {item.level: item for item in level_rows.scalars().all()}

        buckets = {AGE_KIDS: [], AGE_TEENS: [], AGE_ADULTS: []}
        for st in students:
            bucket = age_bucket(st.birth_date)
            if bucket not in buckets:
                continue
            bp = best_points.get(st.id)
            wc = workout_count.get(st.id, 0)
            buckets[bucket].append((st, bp, wc))

        # Группа 5-7 лет внутри «Дети до8» (по возрасту, не по дате рождения)
        kids_57 = [
            it for it in buckets[AGE_KIDS]
            if (age := exact_age(it[0].birth_date)) is not None and 5 <= age <= 7
        ]

        by_title_57: dict[str, list] = {}
        for it in kids_57:
            by_title_57.setdefault(it[0].title or "Новичок", []).append(it)

        def _kids57_breakdown(sort_mode: str) -> list[str]:
            """Подразбивка 5-7 лет по User.title в заданной сортировке."""
            if not kids_57:
                return []
            lines = ["  ┌ Подразбивка 5-7 лет по User.title"]
            for title in sorted(by_title_57.keys()):
                lines.append(f"  │ {title}:")
                sub_lines = _bucket_lines(
                    by_title_57[title], sort_mode, level_requirements
                )
                lines.extend("  │ " + ln for ln in sub_lines)
            lines.append("  └")
            lines.append("")
            return lines

        bucket_labels = {
            AGE_KIDS: f"👶 {AGE_KIDS}",
            AGE_TEENS: f"👦 {AGE_TEENS}",
            AGE_ADULTS: f"👨 {AGE_ADULTS}",
        }

        out_lines: list[str] = []

        # ---- Рейтинг по опыту ----
        out_lines.append(_header("exp"))
        out_lines.append("")

        for bucket in (AGE_KIDS, AGE_TEENS, AGE_ADULTS):
            grp = buckets[bucket]
            out_lines.append(bucket_labels[bucket])
            if not grp:
                out_lines.append("  (нет спортсменов)")
                out_lines.append("")
                continue
            out_lines.extend(_bucket_lines(grp, "exp", level_requirements))
            out_lines.append("")

        # Подразбивка 5-7 лет внутри «Дети до8» по User.title
        out_lines.extend(_kids57_breakdown("exp"))

        # ---- Рейтинг по очкам ----
        out_lines.append(_header("score"))
        out_lines.append("")

        for bucket in (AGE_KIDS, AGE_TEENS, AGE_ADULTS):
            grp = buckets[bucket]
            out_lines.append(bucket_labels[bucket])
            if not grp:
                out_lines.append("  (нет спортсменов)")
                out_lines.append("")
                continue
            out_lines.extend(_bucket_lines(grp, "score", level_requirements))
            out_lines.append("")

        # Подразбивка 5-7 лет внутри «Дети до8» по User.title — по очкам
        out_lines.extend(_kids57_breakdown("score"))

    print("\n".join(out_lines))


if __name__ == "__main__":
    asyncio.run(main())
