import logging
from typing import List, Tuple
from sqlalchemy import select
from sqlalchemy.orm import Session
from models import Trick, LevelExperience, XpPenalty, TrickLog, User

import math

logger = logging.getLogger(__name__)


async def calculate_single_trick(
    trick: Trick,
    cone_line: str,
    quantity: int,
    execution_multiplier: float,
    skater_level: int,
    db_session,
) -> Tuple[float, int]:
    """
    Рассчитывает спортивные баллы (points) и игровой опыт (EXP) за ОДИН подход трюка.
    """
    # 0. Защита: количество конусов должно быть положительным числом.
    # Без проверки quantity=0 обнуляет баллы (bonus_multiplier = 0/base),
    # а отрицательное дает отрицательный bonus_multiplier -> отрицательный XP.
    if quantity is None or quantity <= 0:
        return 0.0, 0

    # 1. Выбираем коэффициент дорожки
    line_coeff = 1.0
    if cone_line == "50":
        line_coeff = trick.coeff_50
    elif cone_line == "80":
        line_coeff = trick.coeff_80
    elif cone_line == "120":
        line_coeff = trick.coeff_120

    # 2. Расчет спортивных баллов
    # Базовый расчет: база * коэф_линии  * коэф_качества
    raw_points = trick.base_tech_points * line_coeff * execution_multiplier

    # этот бонус и для спорта, и для игры
    # Бонус за превышение базового количества конусов: +extra_bonus_pct × √(конусов сверх базы)
    # (не линейно: каждый следующий конус дает меньше, чем предыдущий)
    # сознательно не делаем штравы на отклонения в меньшую сторону - там не все так просто.
    # в данный момент всё индивидуально. Как решит тренер, параметром  execution_multiplier
    bonus_multiplier = 1.0
    if quantity > trick.base_quantity:
        extra_cones = quantity - trick.base_quantity
        bonus_pct = (
            math.sqrt(extra_cones) * trick.extra_bonus_pct
        )  # По умолчанию 0.05 (5%)
        bonus_multiplier += bonus_pct
    elif trick.base_quantity > 0:
        bonus_multiplier = max(0.0, quantity / trick.base_quantity)

    calculated_points = raw_points * bonus_multiplier

    # 2. Расчет игрового опыта (EXP)
    raw_xp = (
        trick.base_xp * line_coeff * quantity * execution_multiplier * bonus_multiplier
    )

    # 3. Проверка разницы уровней (Спортсмен vs Тир трюка)
    level_diff = skater_level - trick.trick_tier
    xp_multiplier = 1.0

    if level_diff > 9:
        xp_multiplier = 0.01
    elif level_diff > 0:
        penalty = await db_session.scalar(
            select(XpPenalty).where(XpPenalty.level_difference == level_diff)
        )
        if penalty:
            xp_multiplier = penalty.xp_multiplier

    calculated_xp = int(raw_xp * xp_multiplier)

    return round(calculated_points, 2), max(0, calculated_xp)


async def _xp_multiplier_for_tier(
    skater_level: int, trick_tier: int, db_session
) -> float:
    """Единый множитель EXP за разницу уровня спортсмена и тира трюка."""
    level_diff = skater_level - trick_tier
    if level_diff > 9:
        return 0.01
    if level_diff > 0:
        penalty = await db_session.scalar(
            select(XpPenalty).where(XpPenalty.level_difference == level_diff)
        )
        if penalty:
            return float(penalty.xp_multiplier)
    return 1.0


def _is_combo_log(log: TrickLog) -> bool:
    """Нормализует исторический маркер '-' в обычный одиночный трюк."""
    return bool(log.combo_id and log.combo_id != "-")

# Параметры бонусов за плотность спортивного пула.
# Плотность 70% — нижняя граница без бонуса, 90% — граница максимального бонуса.
DENSITY_BONUS_START_RATIO = 0.70
DENSITY_BONUS_FULL_RATIO = 0.90
TOP8_DENSITY_MAX_BONUS = 0.03
TAIL_DENSITY_MAX_BONUS_PER_CANDIDATE = 0.005
TAIL_DENSITY_MAX_CANDIDATES = 4


def _density_bonus_rate(ratio: float | None, max_bonus_rate: float) -> float:
    """Возвращает плавный бонус (доля от базы) по относительной плотности.

    Ниже 70% бонус равен нулю; от 70% до 90% растет линейно;
    на 90% и выше достигает заданного максимума.
    """
    if ratio is None or max_bonus_rate <= 0:
        return 0.0
    span = DENSITY_BONUS_FULL_RATIO - DENSITY_BONUS_START_RATIO
    progress = (float(ratio) - DENSITY_BONUS_START_RATIO) / span
    return max(0.0, min(1.0, progress)) * max_bonus_rate


async def calculate_workout_result(
    trick_logs: List[TrickLog],
    skater: User,
    db_session,
    level_reqs: LevelExperience | None = None,
) -> dict:
    """
    Единый калькулятор тренировки.

    Возвращает полный JSON-совместимый снимок: кандидаты спортивного пула,
    кандидаты EXP, коэффициенты повторов, зачётные элементы и итоговые суммы.
    Именно этот результат используется при закрытии тренировки и в preview.
    """
    logs = list(trick_logs or [])
    if level_reqs is None:
        level_reqs = await db_session.get(LevelExperience, skater.level)

    # Фактические настройки берём из LevelExperience; fallback соответствует
    # текущим настройкам проекта: максимум 5 записей EXP и минимум 2 категории.
    max_logs_for_xp = max(
        0, int(level_reqs.max_workout_logs if level_reqs else 5)
    )
    min_categories = max(
        0, int(level_reqs.min_trick_categories if level_reqs else 2)
    )

    trick_ids = list({log.trick_id for log in logs})
    tricks = (
        await db_session.scalars(select(Trick).where(Trick.id.in_(trick_ids)))
    ).all() if trick_ids else []
    trick_by_id = {trick.id: trick for trick in tricks}

    def variation_count(trick_id: int) -> int:
        trick = trick_by_id.get(trick_id)
        return max(1, int(getattr(trick, "variation_count", 1) or 1))

    categories = {
        (trick_by_id[log.trick_id].category or "others")
        for log in logs
        if log.trick_id in trick_by_id
    }
    categories_count = len(categories)
    missing_categories = max(0, min_categories - categories_count)
    points_penalty = missing_categories * 3.0
    xp_category_multiplier = max(0.0, 1.0 - missing_categories * 0.1)

    combo_steps: dict[str, list[TrickLog]] = {}
    solo_logs: list[TrickLog] = []
    for log in logs:
        if _is_combo_log(log):
            combo_steps.setdefault(str(log.combo_id), []).append(log)
        else:
            solo_logs.append(log)

    for steps in combo_steps.values():
        steps.sort(key=lambda item: (item.combo_step or 0, item.id))

    # Считаем исходные показатели связок один раз. Итог очков связки хранится
    # на последнем шаге как calculated_points + combo_bonus.
    combos: dict[str, dict] = {}
    for combo_id, steps in combo_steps.items():
        last = steps[-1]
        combo_points = round(
            float(last.calculated_points) + float(last.combo_bonus or 0.0), 2
        )
        combo_tricks = [
            trick_by_id[step.trick_id]
            for step in steps
            if step.trick_id in trick_by_id
        ]
        sum_base_xp = sum(float(trick.base_xp or 0) for trick in combo_tricks)
        sum_base_tech = sum(
            float(trick.base_tech_points or 0) for trick in combo_tricks
        )
        base_ratio = sum_base_xp / sum_base_tech if sum_base_tech else 1.0
        avg_quantity = (
            sum(int(step.quantity or 0) for step in steps) / len(steps)
            if steps else 0.0
        )
        length_bonus = 1.0 + 0.15 * max(0, len(steps) - 1)
        raw_combo_xp = (
            combo_points * base_ratio * avg_quantity * 1.4 * length_bonus
        )
        # Сохраняем текущую формулу, видимую в журнале: штраф связки
        # определяется тиром последнего шага (а не средним тиром всех шагов).
        last_trick = trick_by_id.get(steps[-1].trick_id)
        penalty_tier = last_trick.trick_tier if last_trick else 1
        level_diff = skater.level - penalty_tier
        xp_multiplier = 1.0
        if level_diff > 0:
            penalty = await db_session.scalar(
                select(XpPenalty).where(XpPenalty.level_difference == level_diff)
            )
            if penalty:
                xp_multiplier = float(penalty.xp_multiplier)
        standalone_combo_xp = max(0, int(raw_combo_xp * xp_multiplier))
        combos[combo_id] = {
            "combo_id": combo_id,
            "step_log_ids": [int(step.id) for step in steps],
            "step_trick_ids": [int(step.trick_id) for step in steps],
            "step_count": len(steps),
            "combo_points": combo_points,
            "standalone_xp": standalone_combo_xp,
            "raw_xp": round(raw_combo_xp, 4),
            "xp_multiplier": xp_multiplier,
            "xp_penalty_tier": penalty_tier,
            "sport_k": 0,
            "sport_n": len(steps),
            "sport_ratio": 1.0,
            "final_points": combo_points,
            "xp_k": 0,
            "xp_n": len(steps),
            "xp_ratio": 1.0,
            "final_xp": standalone_combo_xp,
            "sport_selected": False,
            "xp_selected": False,
        }

    # ------------------------------------------------------------------
    # СПОРТ: одиночные подходы и шаги всех связок делят один пул trick_id.
    # Для каждого trick_id сохраняем только variation_count лучших результатов.
    # ------------------------------------------------------------------
    trick_sport_candidates: list[dict] = []
    candidates_by_trick: dict[int, list[dict]] = {}
    for log in logs:
        kind = "combo_step" if _is_combo_log(log) else "single"
        candidate = {
            "kind": kind,
            "log_id": int(log.id),
            "combo_id": str(log.combo_id) if _is_combo_log(log) else None,
            "trick_id": int(log.trick_id),
            "points": round(float(log.calculated_points or 0.0), 2),
            "variation_count": variation_count(log.trick_id),
            "selected_by_variation": False,
            "in_top8": False,
        }
        trick_sport_candidates.append(candidate)
        candidates_by_trick.setdefault(log.trick_id, []).append(candidate)

    selected_trick_candidates: list[dict] = []
    for trick_id, candidates in candidates_by_trick.items():
        candidates.sort(key=lambda item: (-item["points"], item["log_id"]))
        keep = variation_count(trick_id)
        for candidate in candidates[:keep]:
            candidate["selected_by_variation"] = True
            selected_trick_candidates.append(candidate)

    # Отдельная конкуренция combo-сущностей. Шаги предыдущих связок расходуют
    # вариации даже тогда, когда коэффициент текущей связки равен нулю.
    combo_sport_usage: dict[int, int] = {}
    combo_sport_candidates: list[dict] = []
    for combo_id, combo in sorted(
        combos.items(),
        key=lambda item: (-item[1]["combo_points"], item[0]),
    ):
        steps = combo_steps[combo_id]
        n_steps = len(steps)
        k_exhausted = sum(
            1
            for step in steps
            if combo_sport_usage.get(step.trick_id, 0) >= variation_count(step.trick_id)
        )
        ratio = max(0.0, (n_steps - k_exhausted) / n_steps) if n_steps else 0.0
        final_points = round(combo["combo_points"] * ratio, 2)
        combo["sport_k"] = k_exhausted
        combo["sport_n"] = n_steps
        combo["sport_ratio"] = round(ratio, 4)
        combo["final_points"] = final_points
        candidate = {
            "kind": "combo",
            "combo_id": combo_id,
            "points": final_points,
            "standalone_points": combo["combo_points"],
            "k": k_exhausted,
            "n": n_steps,
            "ratio": round(ratio, 4),
            "eligible": ratio > 0.0,
            "in_top8": False,
        }
        combo_sport_candidates.append(candidate)

        # Все шаги расходуют вариации для следующих combo, в том числе ratio=0.
        for step in steps:
            combo_sport_usage[step.trick_id] = (
                combo_sport_usage.get(step.trick_id, 0) + 1
            )

    sport_pool = list(selected_trick_candidates)
    sport_pool.extend(
        candidate for candidate in combo_sport_candidates if candidate["eligible"]
    )
    sport_pool.sort(
        key=lambda item: (
            -item["points"],
            item["kind"],
            item.get("log_id", 0),
            item.get("combo_id") or "",
        )
    )
    # Фиксируем единый ранг всего спортивного пула. TOP-8 остается основным
    # зачетом, а места №9–12 используются только для бонуса за плотность хвоста.
    for rank, candidate in enumerate(sport_pool, start=1):
        candidate["rank"] = rank

    sport_top = sport_pool[:8]
    sport_tail = sport_pool[8 : 8 + TAIL_DENSITY_MAX_CANDIDATES]
    sport_used_log_ids = {
        item["log_id"] for item in sport_top if item["kind"] != "combo"
    }
    sport_used_combo_ids = {
        item["combo_id"] for item in sport_top if item["kind"] == "combo"
    }
    for candidate in trick_sport_candidates:
        candidate["in_top8"] = candidate["log_id"] in sport_used_log_ids
    for candidate in combo_sport_candidates:
        candidate["in_top8"] = candidate["combo_id"] in sport_used_combo_ids
    for combo_id, combo in combos.items():
        combo["sport_selected"] = combo_id in sport_used_combo_ids

    sport_base_points = sum(item["points"] for item in sport_top) / 8.0

    # ------------------------------------------------------------------
    # БОНУС ЗА ПЛОТНОСТЬ TOP-8 (максимум 3%).
    # Сравниваем среднее нижней половины зачета (места №5–8) со средним
    # верхней половины (места №1–4). Это мотивирует подтягивать именно
    # нижние позиции TOP-8, не уменьшая очки ни одного отдельного трюка.
    #
    # 70% — порог начала бонуса, 90% — максимум 3%. Между ними бонус
    # растет линейно. Бонус считается от исходного среднего TOP-8.
    # ------------------------------------------------------------------
    top8_upper_avg: float | None = None
    top8_lower_avg: float | None = None
    top8_density_ratio: float | None = None
    top8_density_bonus_rate = 0.0

    if len(sport_top) == 8:
        top8_upper_avg = sum(item["points"] for item in sport_top[:4]) / 4.0
        top8_lower_avg = sum(item["points"] for item in sport_top[4:8]) / 4.0
        if top8_upper_avg > 0:
            top8_density_ratio = top8_lower_avg / top8_upper_avg
            top8_density_bonus_rate = _density_bonus_rate(
                top8_density_ratio, TOP8_DENSITY_MAX_BONUS
            )

    top8_density_bonus_points = sport_base_points * top8_density_bonus_rate

    # ------------------------------------------------------------------
    # БОНУС ЗА ПЛОТНОСТЬ ХВОСТА TOP-12 (максимум 2% суммарно).
    # База сравнения — среднее мест №5–8, а НЕ только восьмое место.
    # Поэтому слабые записи №9–12 не получают бонус лишь потому, что №8
    # оказался слабым. Каждый кандидат №9–12 сравнивается с этой базой:
    # 70% и ниже — 0%; 90% и выше — 0.5%; между ними — линейно.
    # Каждый из максимум четырех кандидатов может дать до 0.5%, итого
    # максимум 2%. Хвост не влияет на TOP-8 и не меняет очки кандидатов.
    # ------------------------------------------------------------------
    tail_baseline_avg = top8_lower_avg
    tail_bonus_candidates: list[dict] = []
    tail_density_bonus_rate = 0.0

    if tail_baseline_avg is not None and tail_baseline_avg > 0:
        for candidate in sport_tail:
            tail_ratio = candidate["points"] / tail_baseline_avg
            candidate_bonus_rate = _density_bonus_rate(
                tail_ratio, TAIL_DENSITY_MAX_BONUS_PER_CANDIDATE
            )
            candidate_bonus_points = sport_base_points * candidate_bonus_rate
            tail_density_bonus_rate += candidate_bonus_rate
            tail_bonus_candidates.append({
                "rank": int(candidate["rank"]),
                "kind": candidate["kind"],
                "log_id": candidate.get("log_id"),
                "combo_id": candidate.get("combo_id"),
                "trick_id": candidate.get("trick_id"),
                "points": round(float(candidate["points"]), 4),
                "baseline_avg": round(tail_baseline_avg, 4),
                "ratio": round(tail_ratio, 6),
                "bonus_rate": round(candidate_bonus_rate, 8),
                "bonus_points": round(candidate_bonus_points, 4),
            })

    # Защитный cap: №9–12 вместе не могут дать больше 2%.
    tail_density_bonus_rate = min(0.02, tail_density_bonus_rate)
    tail_density_bonus_points = sport_base_points * tail_density_bonus_rate

    # Бонусы прибавляются к исходному среднему TOP-8. Штраф за недобор
    # категорий применяется после этого как и прежде; его величина/правило
    # не меняются. EXP и все формулы связок здесь не затрагиваются.
    total_density_bonus_points = (
        top8_density_bonus_points + tail_density_bonus_points
    )
    sport_score_before_category_penalty = (
        sport_base_points + total_density_bonus_points
    )
    final_sport_score = (
        round(sport_score_before_category_penalty - points_penalty, 2)
        if logs else 0.0
    )

    density_bonus = {
        "top8": {
            "upper_avg": round(top8_upper_avg, 4) if top8_upper_avg is not None else None,
            "lower_avg": round(top8_lower_avg, 4) if top8_lower_avg is not None else None,
            "ratio": round(top8_density_ratio, 6) if top8_density_ratio is not None else None,
            "bonus_rate": round(top8_density_bonus_rate, 8),
            "bonus_percent": round(top8_density_bonus_rate * 100, 4),
            "bonus_points": round(top8_density_bonus_points, 4),
            "max_bonus_rate": TOP8_DENSITY_MAX_BONUS,
        },
        "tail": {
            "baseline_avg": round(tail_baseline_avg, 4) if tail_baseline_avg is not None else None,
            "candidates": tail_bonus_candidates,
            "candidate_count": len(tail_bonus_candidates),
            "bonus_rate": round(tail_density_bonus_rate, 8),
            "bonus_percent": round(tail_density_bonus_rate * 100, 4),
            "bonus_points": round(tail_density_bonus_points, 4),
            "max_bonus_rate": 0.02,
            "max_candidate_bonus_rate": TAIL_DENSITY_MAX_BONUS_PER_CANDIDATE,
        },
        "total_bonus_rate": round(
            top8_density_bonus_rate + tail_density_bonus_rate, 8
        ),
        "total_bonus_points": round(total_density_bonus_points, 4),
    }

    # ------------------------------------------------------------------
    # EXP: сначала отдельно штрафуем solo, затем отдельно combo.
    # Затем оба независимых пула объединяются в общий top-N (вариант A).
    # ------------------------------------------------------------------
    solo_xp_candidates: list[dict] = []
    solo_usage: dict[int, int] = {}
    for log in sorted(
        solo_logs,
        key=lambda item: (-int(item.calculated_xp or 0), int(item.id)),
    ):
        used_before = solo_usage.get(log.trick_id, 0)
        # variation_count первых повторов свободны; последующие получают 0% EXP.
        k_exhausted = max(
            0, used_before - (variation_count(log.trick_id) - 1)
        )
        ratio = max(0.0, (1 - k_exhausted))
        final_xp = max(0, int(int(log.calculated_xp or 0) * ratio))
        solo_usage[log.trick_id] = used_before + 1
        solo_xp_candidates.append({
            "kind": "single",
            "log_id": int(log.id),
            "trick_id": int(log.trick_id),
            "standalone_xp": int(log.calculated_xp or 0),
            "k": k_exhausted,
            "n": 1,
            "ratio": round(ratio, 4),
            "final_xp": final_xp,
            "in_top5": False,
        })

    combo_xp_usage: dict[int, int] = {}
    combo_xp_candidates: list[dict] = []
    for combo_id, combo in sorted(
        combos.items(),
        key=lambda item: (-item[1]["standalone_xp"], item[0]),
    ):
        steps = combo_steps[combo_id]
        n_steps = len(steps)
        k_exhausted = sum(
            1
            for step in steps
            if combo_xp_usage.get(step.trick_id, 0) >= variation_count(step.trick_id)
        )
        ratio = (
            max(0.25, (n_steps - k_exhausted) / n_steps)
            if n_steps else 0.25
        )
        final_xp = max(0, int(combo["standalone_xp"] * ratio))
        combo["xp_k"] = k_exhausted
        combo["xp_n"] = n_steps
        combo["xp_ratio"] = round(ratio, 4)
        combo["final_xp"] = final_xp
        combo_xp_candidates.append({
            "kind": "combo",
            "combo_id": combo_id,
            "standalone_xp": combo["standalone_xp"],
            "k": k_exhausted,
            "n": n_steps,
            "ratio": round(ratio, 4),
            "final_xp": final_xp,
            "in_top5": False,
        })
        # Как и в спортивном пуле, все шаги связки считаются использованными.
        for step in steps:
            combo_xp_usage[step.trick_id] = (
                combo_xp_usage.get(step.trick_id, 0) + 1
            )

    xp_pool = solo_xp_candidates + combo_xp_candidates
    xp_pool.sort(
        key=lambda item: (
            -item["final_xp"],
            item["kind"],
            item.get("log_id", 0),
            item.get("combo_id") or "",
        )
    )
    xp_top = xp_pool[:max_logs_for_xp]
    xp_used_log_ids = {
        item["log_id"] for item in xp_top if item["kind"] == "single"
    }
    xp_used_combo_ids = {
        item["combo_id"] for item in xp_top if item["kind"] == "combo"
    }
    for candidate in solo_xp_candidates:
        candidate["in_top5"] = candidate["log_id"] in xp_used_log_ids
    for candidate in combo_xp_candidates:
        candidate["in_top5"] = candidate["combo_id"] in xp_used_combo_ids
    for combo_id, combo in combos.items():
        combo["xp_selected"] = combo_id in xp_used_combo_ids

    xp_before_category_penalty = sum(item["final_xp"] for item in xp_top)
    final_xp = int(xp_before_category_penalty * xp_category_multiplier)

    # Связанные с логами сведения для единого renderer'а.
    # Множитель tier-капа (XpPenalty) считаем на момент расчета, чтобы renderer
    # мог отличить штраф за повторение (xp_ratio) от ограничения по tier.
    tier_multipliers: dict[int, float] = {}
    for trick_id, trick in trick_by_id.items():
        tier_multipliers[trick_id] = await _xp_multiplier_for_tier(
            skater.level, trick.trick_tier, db_session
        )

    log_results: dict[str, dict] = {
        str(log.id): {
            "trick_id": int(log.trick_id),
            "sport_selected": False,
            "xp_standalone": int(log.calculated_xp or 0),
            "xp_ratio": None,
            "xp_final": 0,
            "xp_selected": False,
            "xp_tier_multiplier": tier_multipliers.get(int(log.trick_id), 1.0),
        }
        for log in logs
    }
    for candidate in trick_sport_candidates:
        log_results[str(candidate["log_id"])]["sport_selected"] = candidate["in_top8"]
    for candidate in solo_xp_candidates:
        item = log_results[str(candidate["log_id"])]
        item["xp_ratio"] = candidate["ratio"]
        item["xp_final"] = candidate["final_xp"]
        item["xp_selected"] = candidate["in_top5"]

    combos_list = list(combos.values())
    combo_numbers = {combo_id: i for i, combo_id in enumerate(combos.keys(), start=1)}
    for combo in combos_list:
        combo["number"] = combo_numbers[combo["combo_id"]]

    return {
        "version": 3,
        "algorithm": "variation_dedup_density_bonus_v1",
        "training_points": final_sport_score,
        "training_xp": final_xp,
        "categories": {
            "names": sorted(categories),
            "count": categories_count,
            "required": min_categories,
            "missing": missing_categories,
            "points_penalty": round(points_penalty, 2),
            "xp_multiplier": round(xp_category_multiplier, 4),
        },
        "sport": {
            "used": len(sport_top),
            "limit": 8,
            "base_points": round(sport_base_points, 4),
            "points_penalty": round(points_penalty, 2),
            "score": final_sport_score,
            "score_before_category_penalty": round(sport_score_before_category_penalty, 4),
            "density_bonus": density_bonus,
            "top": sport_top,
            "tail": sport_tail,
            "trick_candidates": trick_sport_candidates,
            "combo_candidates": combo_sport_candidates,
        },
        "xp": {
            "used": len(xp_top),
            "limit": max_logs_for_xp,
            "before_category_penalty": xp_before_category_penalty,
            "category_multiplier": round(xp_category_multiplier, 4),
            "total": final_xp,
            "top": xp_top,
            "solo_candidates": solo_xp_candidates,
            "combo_candidates": combo_xp_candidates,
        },
        "logs": log_results,
        "combos": combos_list,
    }


async def calculate_current_workout_totals(
    trick_logs: List[TrickLog], skater: User, db_session
) -> Tuple[float, int]:
    """Совместимый интерфейс: возвращает только общие очки и EXP."""
    result = await calculate_workout_result(trick_logs, skater, db_session)
    return result["training_points"], result["training_xp"]


async def check_level_up(
    current_level: int, current_xp: int, db_session
) -> Tuple[int, bool]:
    """
    Проверяет, набрал ли игрок достаточно опыта для повышения уровня.
    Возвращает: (Новый уровень, Флаг апнулся ли уровень)
    """
    level_upgraded = False
    new_level = current_level

    while True:
        # Ищем требования для СЛЕДУЮЩЕГО уровня
        next_level_reqs = await db_session.get(LevelExperience, new_level + 1)
        if not next_level_reqs:
            break  # Достигнут максимальный уровень (например, 80)

        if current_xp >= next_level_reqs.required_xp:
            new_level += 1
            level_upgraded = True
        else:
            break

    return new_level, level_upgraded


# ==
# РАСЧЕТ КОМБО-СВЯЗОК
# =====================================================================


def combo_bonus_multiplier(diff_points: float) -> float:
    """Процентный множитель связки: table_value = 10 - |diff| трактуется как проценты.
    diff = 1 -> ×1.09, diff = 3 -> ×1.07 (7% как в исходной таблице).
    Если |diff| >= 10 — множитель 1.0 (бонуса нет). Знак не важен."""
    table_value = max(0.0, 10.0 - abs(diff_points))
    return 1.0 + table_value / 100.0


def calculate_combo_step(
    prev_result: float,
    next_trick_points: float,
    db_session=None,
) -> float:
    """
    Расчет Result следующего шага связки:
      diff        = Y - X (без округления, знак не важен)
      multiplier  = 1 + (10 - |diff|)%   # табличное значение как проценты: ×1.09 при diff=1
      Result      = (((X + Y) / 2) + (1.0 if Y >= X else 0.0)) * multiplier
    Если |diff| >= 10 — множитель равен 1 (бонуса нет).
    prev_result - полный Result предыдущего шага (для шага 2 это чистый балл 1-го трюка).
    Result последнего шага и есть стоимость связки - шаги НЕ суммируются.
    db_session оставлен для совместимости вызовов, больше не используется.
    """
    avg = (prev_result + next_trick_points) / 2
    bump = 1.0 if next_trick_points >= prev_result else 0.0
    return (avg + bump) * combo_bonus_multiplier(next_trick_points - prev_result)
