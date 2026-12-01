# -*- coding: utf-8 -*-
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio

from sqlalchemy import select

from calculator import calculate_workout_result
from database import async_session
from models import Trick, TrickLog, User, WorkoutRegistration


async def main():
    async with async_session() as session:
        reg = await session.scalar(
            select(WorkoutRegistration).where(
                WorkoutRegistration.workout_id == 15,
                WorkoutRegistration.student_id == 26,
            )
        )
        student = await session.get(User, 26)
        logs = (
            await session.scalars(
                select(TrickLog).where(TrickLog.workout_id == 15, TrickLog.student_id == 26)
            )
        ).all()
        result = await calculate_workout_result(logs, student, session)

        print(f"СТАРАЯ: points={reg.training_points:.2f}")
        print(f"НОВАЯ:  points={result['training_points']:.2f}\n")

        print("SPORT top-8 (новая схема):")
        for c in result["sport"]["top"]:
            name = ""
            if c["kind"] == "combo":
                name = f"combo {c['combo_id'][:8]}"
            else:
                log = next((l for l in logs if l.id == c["log_id"]), None)
                trick = await session.get(Trick, log.trick_id) if log else None
                name = trick.name if trick else f"log#{c['log_id']}"
            print(f"  {c['points']:.2f}  {name} (kind={c['kind']})")
        print(f"  base_points={result['sport']['base_points']:.4f}  used={result['sport']['used']}/8")
        print(f"  points_penalty={result['sport']['points_penalty']}  categories={result['categories']['count']}/{result['categories']['required']}")
        print("\nВсе trick-кандидаты (sport):")
        for c in sorted(result["sport"]["trick_candidates"], key=lambda x: -x["points"]):
            print(f"  {c['points']:.2f}  log#{c['log_id']} trick#{c['trick_id']} var_keep={c['selected_by_variation']} in_top8={c['in_top8']}")


if __name__ == "__main__":
    asyncio.run(main())
