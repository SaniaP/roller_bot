"""Хендлеры тренера: пакет-агрегатор.

Модули:
- menu.py        — главный экран, отмена, добавление ученика, статистика
- workout.py     — старт/продолжение тренировки, спортсмены на занятии, финализация
- handbook.py    — справочник трюков (просмотр)
- trick_flow.py — общий поток выбора/внесения трюка (тренер + ученик),
                  включая отмену ошибочно внесенного трюка (delete_log)
- review.py      — проверка самостоятельных трюков учеников
- helpers.py     — общие функции (меню, запросы, парсинг ввода)
"""

import logging

from aiogram import Router

from handlers.coach import (
    menu,
    students,
    handbook,
    workout,
    trick_flow,
    review,
    stats,
    combo_builder,
)

logger = logging.getLogger(__name__)

router = Router()
# stats раньше menu: его FSM-хэндлеры отмены («❌ Отмена» в состоянии ввода
# даты/статуса профиля) должны перехватывать нажатие раньше общего
# безстейт-хэндлера отмены из menu.py, который показывает меню тренера.
router.include_router(stats.router)
router.include_router(students.router)
router.include_router(menu.router)
router.include_router(handbook.router)
router.include_router(workout.router)
router.include_router(trick_flow.router)
router.include_router(review.router)
router.include_router(combo_builder.router)
from handlers.coach import autofill
router.include_router(autofill.router)
