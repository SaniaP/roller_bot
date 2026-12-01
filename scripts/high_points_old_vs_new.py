# -*- coding: utf-8 -*-
# python scripts/high_points_old_vs_new.py
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio

from sqlalchemy import select

from calculator import calculate_current_workout_totals, calculate_workout_result
from database import async_session
from models import (
    STATUS_CLOSED,
    Trick,
    TrickLog,
    User,
    Workout,
    WorkoutRegistration,
)


async def main():
    out = []
    async with async_session() as session:
        q = (
            select(WorkoutRegistration, Workout)
            .join(Workout, Workout.id == WorkoutRegistration.workout_id)
            .where(
                WorkoutRegistration.training_points > 34,
                Workout.status == STATUS_CLOSED,
                WorkoutRegistration.final_result_json.is_(None),
            )
            .order_by(Workout.id)
        )
        rows = (await session.execute(q)).all()

        grouped = {}
        for reg, workout in rows:
            grouped.setdefault((workout.id, reg.student_id), []).append((reg, workout))

        for (wid, sid), items in grouped.items():
            reg, workout = items[0]
            student = await session.get(User, sid)
            if student is None:
                continue

            logs = (
                await session.scalars(
                    select(TrickLog).where(
                        TrickLog.workout_id == wid, TrickLog.student_id == sid
                    )
                )
            ).all()

            new_points, new_xp = await calculate_current_workout_totals(logs, student, session)
            result = await calculate_workout_result(logs, student, session)

            out.append("=" * 80)
            out.append(f"Тренировка №{wid} | {workout.date.strftime('%d.%m.%Y') if workout.date else '-'} | спортсмен: {student.full_name} (id={sid}, ур.{student.level})")
            out.append(f"СТАРАЯ: очки={reg.training_points:.2f}, xp=+{reg.training_xp}")
            out.append(f"НОВАЯ:  очки={new_points:.2f}, xp=+{new_xp}  (разница очков: {new_points - reg.training_points:+.2f})")

            logs_sorted = sorted(logs, key=lambda l: (l.combo_id or "", l.combo_step or 0, l.id))
            for log in logs_sorted:
                trick = await session.get(Trick, log.trick_id)
                tname = trick.name if trick else f"Трюк #{log.trick_id}"
                out.append(
                    f"  - {tname} | {log.quantity} кон. ({log.cone_line}) "
                    f"x{log.execution_multiplier} - {log.calculated_points:.2f} очк. | +{log.calculated_xp} EXP"
                    f" (combo_id={log.combo_id}, step={log.combo_step}, bonus={log.combo_bonus})"
                )
            out.append(f"  (категории: {result['categories']['count']}/{result['categories']['required']}, "
                      f"xp_used={result['xp']['used']}/{result['xp']['limit']}, "
                      f"sport_used={result['sport']['used']}/8)")
            out.append("")

    text = "\n".join(out)
    with open("result1.txt", "w", encoding="utf-8") as f:
        f.write(text)
    print("written", len(text))


if __name__ == "__main__":
    asyncio.run(main())
