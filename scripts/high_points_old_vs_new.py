# -*- coding: utf-8 -*-
# python scripts/high_points_old_vs_new.py
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio

from sqlalchemy import select

from calculator import calculate_workout_result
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

            result = await calculate_workout_result(logs, student, session)
            new_points = result["training_points"]
            new_xp = result["training_xp"]

            # Диагностика только читает архивные логи и считает preview в памяти.
            # training_points, training_xp, final_result_json и User.xp не изменяются.
            trick_by_id = {
                trick.id: trick
                for trick in (
                    await session.scalars(
                        select(Trick).where(Trick.id.in_([log.trick_id for log in logs] or [0]))
                    )
                ).all()
            }
            logs_by_id = {int(log.id): log for log in logs}
            combo_steps_by_id = {}
            for log in logs:
                if log.combo_id and log.combo_id != "-":
                    combo_steps_by_id.setdefault(str(log.combo_id), []).append(log)

            out.append("=" * 80)
            out.append(f"Тренировка №{wid} | {workout.date.strftime('%d.%m.%Y') if workout.date else '-'} | спортсмен: {student.full_name} (id={sid}, ур.{student.level})")
            out.append(f"СТАРАЯ: очки={reg.training_points:.2f}, xp=+{reg.training_xp}")
            out.append(f"НОВАЯ:  очки={new_points:.2f}, xp=+{new_xp}  (разница очков: {new_points - reg.training_points:+.2f})")

            # Показываем фактический спортивный пул по местам 1–12:
            # первые восемь — основной зачет, следующие четыре — только хвостовой бонус.
            ranked_candidates = result["sport"]["top"] + result["sport"].get("tail", [])
            out.append("  СПОРТИВНЫЙ ПУЛ (TOP-12):")
            for candidate in ranked_candidates:
                if candidate["kind"] == "combo":
                    steps = sorted(
                        combo_steps_by_id.get(str(candidate["combo_id"]), []),
                        key=lambda item: (item.combo_step or 0, item.id),
                    )
                    label = "СВЯЗКА: " + " → ".join(
                        trick_by_id[step.trick_id].name
                        if step.trick_id in trick_by_id else f"Трюк #{step.trick_id}"
                        for step in steps
                    )
                else:
                    log = logs_by_id.get(candidate.get("log_id"))
                    trick = trick_by_id.get(log.trick_id) if log else None
                    label = trick.name if trick else f"log#{candidate.get('log_id')}"
                    if candidate["kind"] == "combo_step":
                        label = "шаг связки: " + label
                mark = "ЗАЧЕТ" if int(candidate["rank"]) <= 8 else "ХВОСТ"
                out.append(
                    f"    №{candidate['rank']:>2} [{mark}] "
                    f"{candidate['points']:.2f} — {label}"
                )

            density = result["sport"].get("density_bonus", {})
            top8 = density.get("top8", {})
            if top8.get("ratio") is not None:
                out.append(
                    f"  ПЛОТНОСТЬ TOP-8: верхняя половина={top8['upper_avg']:.2f}, "
                    f"нижняя половина={top8['lower_avg']:.2f}, "
                    f"плотность={top8['ratio'] * 100:.2f}%, "
                    f"бонус=+{top8['bonus_percent']:.2f}% "
                    f"(+{top8['bonus_points']:.2f} очк.)"
                )
            tail = density.get("tail", {})
            if tail.get("candidates"):
                for item in tail["candidates"]:
                    out.append(
                        f"  ХВОСТ №{item['rank']}: {item['points']:.2f} / "
                        f"база {item['baseline_avg']:.2f} = {item['ratio'] * 100:.2f}%, "
                        f"бонус=+{item['bonus_rate'] * 100:.2f}% "
                        f"(+{item['bonus_points']:.2f} очк.)"
                    )
                out.append(
                    f"  ИТОГО БОНУС ХВОСТА: +{tail['bonus_percent']:.2f}% "
                    f"(+{tail['bonus_points']:.2f} очк.)"
                )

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
    # Отдельный файл не перезаписывает существующие диагностические отчеты.
    report_path = "density_preview_report.txt"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"Отчет сохранен: {report_path} ({len(text)} символов)")


if __name__ == "__main__":
    asyncio.run(main())
