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
from sqlalchemy import select, func, and_, or_
from database import async_session
from models import (
    Workout,
    WorkoutRegistration,
    TrickLog,
    Trick,
    User,
    LevelExperience,
)
from calculator import calculate_single_trick, calculate_workout_result

# === Настройка ===
WORKOUT_ID = 143       # ID тренировки (Workout), к которой привязана регистрация
STUDENT_ID = 30       # ID ученика (WorkoutRegistration.student_id)
TRICK_ID = 102         # ID трюка для добавления в TrickLog
QUANTITY = 4         # количество конусов
CONE_LINE = "80"     # дорожка ("50" / "80" / "120")
EXECUTION_MULTIPLIER = 1.0  # качество исполнения (1.0 = без поправки)



async def _historical_level_reqs(session, student_id: int, workout: Workout) -> LevelExperience | None:
    """Восстанавливает уровень спортсмена на момент тренировки.

    Суммируем training_xp из всех закрытых тренировок, ПРЕДШЕСТВУЮЩИХ данной
    (по дате, затем по id), и определяем уровень из LevelExperience.
    """
    cum_xp = await session.scalar(
        select(func.coalesce(func.sum(WorkoutRegistration.training_xp), 0))
        .join(Workout, Workout.id == WorkoutRegistration.workout_id)
        .where(
            WorkoutRegistration.student_id == student_id,
            Workout.status == "closed",
            or_(
                Workout.date < workout.date,
                and_(Workout.date == workout.date, Workout.id < workout.id),
            ),
        )
    ) or 0

    level = 1
    all_reqs = (
        await session.execute(select(LevelExperience).order_by(LevelExperience.level))
    ).scalars().all()
    for le in all_reqs:
        if le.required_xp <= cum_xp:
            level = max(level, le.level)

    return await session.get(LevelExperience, level)


async def _recalc_xp_with_historical_level(log: TrickLog, student: User, session,
                                           historical_level: int) -> None:
    """Пересчитать calculated_xp лога с штрафом trick_tier по историческому уровню."""
    trick = await session.get(Trick, log.trick_id)
    if not trick:
        return
    _, xp = await calculate_single_trick(
        trick, log.cone_line, log.quantity,
        log.execution_multiplier, historical_level, session
    )
    log.calculated_xp = xp


async def main():
    async with async_session() as session:
        # Проверяем тренировку
        workout = await session.get(Workout, WORKOUT_ID)
        if not workout:
            print(f"[ERROR] Тренировка с id={WORKOUT_ID} не найдена")
            return

        # Проверяем регистрацию ученика на эту тренировку (WorkoutRegistration)
        reg = await session.execute(
            select(WorkoutRegistration).where(
                WorkoutRegistration.workout_id == WORKOUT_ID,
                WorkoutRegistration.student_id == STUDENT_ID,
            )
        )
        reg = reg.scalar_one_or_none()
        if not reg:
            print(
                f"[ERROR] Ученик id={STUDENT_ID} не зарегистрирован на тренировку id={WORKOUT_ID}"
            )
            return

        # Проверяем трюк
        trick = await session.get(Trick, TRICK_ID)
        if not trick:
            print(f"[ERROR] Трюк с id={TRICK_ID} не найден")
            return

        # Проверяем ученика
        student = await session.get(User, STUDENT_ID)
        if not student:
            print(f"[ERROR] Ученик с id={STUDENT_ID} не найден")
            return

        # 1) Определяем уровень на момент тренировки (ретровика)
        historical_level_reqs = await _historical_level_reqs(session, STUDENT_ID, workout)
        if historical_level_reqs is None:
            historical_level_reqs = await session.get(LevelExperience, student.level)
        historical_level = historical_level_reqs.level

        print(f"[INFO] Уровень на момент тренировки: {historical_level} "
              f"(текущий: {student.level}), max_workout_logs={historical_level_reqs.max_workout_logs}")

        # 2) Создаём запись лога трюка (с штрафом trick_tier по историческому уровню)
        points, xp = await calculate_single_trick(
            trick, CONE_LINE, QUANTITY, EXECUTION_MULTIPLIER, historical_level, session
        )

        log = TrickLog(
            workout_id=WORKOUT_ID,
            student_id=STUDENT_ID,
            trick_id=TRICK_ID,
            cone_line=CONE_LINE,
            quantity=QUANTITY,
            execution_multiplier=EXECUTION_MULTIPLIER,
            calculated_points=points,
            calculated_xp=xp,
            needs_review=False,
        )
        session.add(log)
        await session.flush()

        # 3) Загружаем все логи этого ученика на эту тренировку
        logs = (
            await session.scalars(
                select(TrickLog).where(
                    TrickLog.workout_id == WORKOUT_ID,
                    TrickLog.student_id == STUDENT_ID,
                )
            )
        ).all()

        # 4) Пересчитать calculated_xp для ВСЕХ логов со штрафом trick_tier
        #    по историческому уровню (чтобы старые логи тоже miały корректный штраф)
        for l in logs:
            await _recalc_xp_with_historical_level(l, student, session, historical_level)

        # 5) Пересчитываем итоги всей тренировки с историческим LevelExperience
        result = await calculate_workout_result(logs, student, session, historical_level_reqs)

        reg.training_points = result["training_points"]
        reg.training_xp = result["training_xp"]

        await session.commit()

        print(
            f"[OK] Добавлен TrickLog id={log.id}: workout={WORKOUT_ID}, "
            f"student={STUDENT_ID} ({student.full_name}), trick={TRICK_ID} ({trick.name}), "
            f"pts={points}, xp={xp}"
        )
        print(
            f"[OK] WorkoutRegistration id={reg.id} обновлён: "
            f"training_points={reg.training_points:.2f}, training_xp={reg.training_xp}"
        )
        print(
            f"[INFO] xp.total={result['xp']['total']}, xp.used={result['xp']['used']}, "
            f"limit={result['xp']['limit']}"
        )


if __name__ == "__main__":
    asyncio.run(main())
