# -*- coding: utf-8 -*-
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio
import random
import string
from datetime import datetime

from sqlalchemy import select, func

from database import async_session
from models import (
    STATUS_ACTIVE,
    STATUS_CLOSED,
    CoachStudent,
    TrickLog,
    User,
    Workout,
    WorkoutRegistration,
)

STUDENT_IDS = [15, 16, 17, 18, 19, 20, 21, 22]


def gen_pin() -> str:
    return "".join(random.choices(string.digits, k=4))


async def last_closed_workout_id(session, student_id: int) -> int | None:
    return await session.scalar(
        select(func.max(WorkoutRegistration.workout_id))
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id == student_id,
            Workout.status == STATUS_CLOSED,
        )
    )


async def main():
    async with async_session() as session:
        by_coach: dict[int, list[int]] = {}
        for sid in STUDENT_IDS:
            coach_id = await session.scalar(
                select(CoachStudent.coach_id).where(CoachStudent.student_id == sid)
            )
            if coach_id is None:
                print(f"Участник {sid}: тренер не найден, пропуск")
                continue
            by_coach.setdefault(coach_id, []).append(sid)

        for coach_id, sids in by_coach.items():
            workout = Workout(
                date=datetime.now(),
                status=STATUS_ACTIVE,
                pin_code=gen_pin(),
                coach_id=coach_id,
                is_solo=False,
            )
            session.add(workout)
            await session.flush()

            for sid in sids:
                session.add(WorkoutRegistration(workout_id=workout.id, student_id=sid))

                src_wid = await last_closed_workout_id(session, sid)
                if src_wid is None:
                    print(f"  участник {sid}: нет закрытых тренировок, пропуск копирования")
                    continue

                src_logs = (
                    await session.scalars(
                        select(TrickLog).where(
                            TrickLog.workout_id == src_wid,
                            TrickLog.student_id == sid,
                        )
                    )
                ).all()

                for log in src_logs:
                    session.add(TrickLog(
                        workout_id=workout.id,
                        student_id=sid,
                        trick_id=log.trick_id,
                        combo_id=log.combo_id,
                        combo_step=log.combo_step,
                        combo_bonus=log.combo_bonus,
                        cone_line=log.cone_line,
                        quantity=log.quantity,
                        execution_multiplier=log.execution_multiplier,
                        calculated_points=log.calculated_points,
                        calculated_xp=log.calculated_xp,
                        needs_review=log.needs_review,
                    ))
                print(f"  участник {sid}: скопировано {len(src_logs)} трюков из тренировки #{src_wid}")

            await session.commit()
            print(f"Тренер {coach_id}: создана тренировка #{workout.id}, PIN={workout.pin_code}, участники: {sids}")


if __name__ == "__main__":
    asyncio.run(main())
