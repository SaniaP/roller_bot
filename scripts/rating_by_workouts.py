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
from sqlalchemy import select, func, or_
from database import async_session
import models
from models import STATUS_CLOSED, User, Workout, WorkoutRegistration, CoachStudent, LevelExperience
from handlers.coach.helpers import level_progress_percent, draw_progress_bar
from calculator import calculate_workout_result


async def _best_training_points(session, student_id):
    return await session.scalar(
        select(func.max(WorkoutRegistration.training_points))
        .where(
            WorkoutRegistration.student_id == student_id,
            Workout.status == STATUS_CLOSED,
            or_(Workout.is_solo.is_(False), Workout.community_id.is_not(None)),
        )
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
    )


async def _closed_count(session, student_id):
    return await session.scalar(
        select(func.count())
        .select_from(WorkoutRegistration)
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id == student_id,
            Workout.status == STATUS_CLOSED,
        )
    ) or 0


async def main():
    async with async_session() as session:
        students = (await session.execute(
            select(User).where(
                User.role == "student",
                User.is_approved.is_(True),
                User.is_solo.is_(False),
                User.id.in_(select(CoachStudent.student_id).distinct()),
            )
        )).scalars().all()

        groups = {">2": [], "2": [], "1": []}
        for st in students:
            cnt = await _closed_count(session, st.id)
            if cnt > 2:
                groups[">2"].append((st, cnt))
            elif cnt == 2:
                groups["2"].append((st, cnt))
            elif cnt == 1:
                groups["1"].append((st, cnt))

        for key, label in ((">2", "Более 2 закрытых тренировок"),
                           ("2", "2 закрытых тренировки"),
                           ("1", "1 закрытая тренировка")):
            print(f"\n=== {label} ===")
            grp = sorted(groups[key], key=lambda x: (x[0].level, x[0].xp), reverse=True)
            if not grp:
                print("  (нет учеников)")
                continue
            for i, (st, cnt) in enumerate(grp, start=1):
                bp = await _best_training_points(session, st.id)
                bp_str = f"{bp:.1f}" if bp is not None else "—"
                next_reqs = await session.get(LevelExperience, st.level + 1)
                if next_reqs:
                    cur_reqs = await session.get(LevelExperience, st.level)
                    prev_xp = cur_reqs.required_xp if cur_reqs else 0
                    percent = level_progress_percent(st.xp, prev_xp, next_reqs.required_xp)
                    bar = draw_progress_bar(percent)
                else:
                    bar = "🏆 Максимальный уровень достигнут!"
                print(f"{i}. {st.full_name} — {st.level} LVL, BP: {bp_str}, закрытых: {cnt}")
                #print(f"   {bar}")


if __name__ == "__main__":
    asyncio.run(main())
