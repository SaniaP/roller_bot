# -*- coding: utf-8 -*-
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
                WorkoutRegistration.training_points > 38,
                Workout.status == STATUS_CLOSED,
                WorkoutRegistration.final_result_json.is_(None),
            )
            .order_by(Workout.id)
        )
        rows = (await session.execute(q)).all()

        grouped = {}
        for reg, workout in rows:
            grouped.setdefault((workout.id, reg.student_id), []).append((reg, workout))

        diff_count = 0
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

            if abs(reg.training_points - new_points) <= 0.01:
                continue

            diff_count += 1
            name = student.full_name
            block = []
            block.append("=" * 80)
            block.append(f"Тренировка №{wid} | {workout.date.strftime('%d.%m.%Y') if workout.date else '-'} | спортсмен: {name} (id={sid}, ур.{student.level})")
            block.append(f"Старая схема: очки={reg.training_points:.2f}, xp=+{reg.training_xp}")
            block.append(f"Новая схема:  очки={new_points:.2f}, xp=+{new_xp}  (разница очков: {new_points - reg.training_points:+.2f})")

            logs_sorted = sorted(logs, key=lambda l: (l.combo_id or "", l.combo_step or 0, l.id))
            for log in logs_sorted:
                trick = await session.get(Trick, log.trick_id)
                tname = trick.name if trick else f"Трюк #{log.trick_id}"
                block.append(
                    f"  - {tname} | {log.quantity} кон. ({log.cone_line}) "
                    f"x{log.execution_multiplier} - {log.calculated_points:.2f} очк. | +{log.calculated_xp} EXP"
                    f" (combo_id={log.combo_id}, step={log.combo_step}, bonus={log.combo_bonus})"
                )
            block.append(f"  (категории: {result['categories']['count']}/{result['categories']['required']}, "
                        f"xp_used={result['xp']['used']}/{result['xp']['limit']}, "
                        f"sport_used={result['sport']['used']}/8)")
            block.append("")
            out.extend(block)

        out.insert(0, f"Найдено отличающихся тренировок: {diff_count}\n")

    text = "\n".join(out)
    with open("result.txt", "w", encoding="utf-8") as f:
        f.write(text)
    print("written", len(text))


if __name__ == "__main__":
    asyncio.run(main())
