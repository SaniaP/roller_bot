# services/profile_card.py
#
# Сборка данных для карточки профиля.
# Вся логика рейтинга/трюков живёт здесь (перенесено из scripts/community_rating_detail.py).
# Общие правила сообщества — в services/community_rules.py.

from typing import TypedDict, List, Dict, Tuple
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import LevelExperience, Trick, TrickLog, User
from handlers.coach.helpers import level_progress_percent
from services.community_rules import (
    AGE_ADULTS,
    AGE_KIDS,
    AGE_TEENS,
    EXCLUDE_COACH_ROLE,
    EXCLUDE_USER_IDS,
    MIN_WORKOUTS,
    _aggregates,
    _community_students,
    _sort_key,
    age_bucket,
)

# Короткие метки возрастных категорий для карточки профиля.
# Ключи — реальные значения age_bucket(). Для карточки нужны именно короткие.
SHORT_AGE_LABELS = {
    AGE_KIDS: "5-7",
    AGE_TEENS: "8-17",
    AGE_ADULTS: "18+",
    None: "не указан",
}

# Трюк, который считается «подводящим» и пропускается при выборе коронного.
EXCLUDE_CROWN_TRICK_ID = 117

# Порядок возрастных категорий (используется при распределении по группам).
BUCKETS = (AGE_KIDS, AGE_TEENS, AGE_ADULTS, None)


class AwardItem(TypedDict):
    rank: int
    text: str  # без "N место", только описание зачёта


class ProfileCardData(TypedDict, total=False):
    # --- ОБЯЗАТЕЛЬНЫЕ ---
    name: str
    level: int
    progress: float  # 0..100
    bp: float  # best_points
    age_category: str  # короткая метка из SHORT_AGE_LABELS

    # --- ОПЦИОНАЛЬНЫЕ ---
    status: str  # CUSTOM_STATUS
    hardest_trick: str
    hardest_trick_bp: float
    signature_trick: str
    signature_trick_exp: int
    awards: List[AwardItem]  # [] -> рендерер сам подставит мотивацию


# Кэш снимка сообщества: items + level_requirements + карты рангов.
_SNAPSHOT_CACHE: Dict[str, Tuple[float, dict]] = {}
_SNAPSHOT_TTL = 300  # 5 минут


# =====================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================


def _bucket(user: User):
    bucket = age_bucket(user.birth_date)
    return bucket if bucket in BUCKETS else None


def _sort_item(item, sort_mode: str):
    user, best_points, workout_count, _ = item
    return _sort_key((user, best_points, workout_count), sort_mode)


async def _trick_stats(session, student_ids):
    if not student_ids:
        return []
    rows = (
        await session.execute(
            select(
                TrickLog.student_id,
                Trick.id,
                Trick.name,
                TrickLog.calculated_points,
                TrickLog.calculated_xp,
            )
            .join(Trick, Trick.id == TrickLog.trick_id)
            .where(TrickLog.student_id.in_(student_ids))
        )
    ).all()
    return rows


def _aggregate_trick_logs(rows):
    stats = {}
    for student_id, trick_id, name, points, xp in rows:
        item = stats.setdefault(student_id, {"hardest": None, "crown": {}})
        trick_name = name or "Без названия"

        if points is not None:
            candidate = (points, xp or 0, trick_name)
            if item["hardest"] is None or candidate > item["hardest"]:
                item["hardest"] = candidate

        if trick_id == EXCLUDE_CROWN_TRICK_ID:
            continue
        entry = item["crown"].setdefault(trick_id, {"name": trick_name, "xp": 0})
        entry["xp"] += xp or 0

    result = {}
    for student_id, item in stats.items():
        hardest = item["hardest"]
        crown_id, crown_entry = (
            max(
                item["crown"].items(),
                key=lambda pair: (pair[1]["xp"], pair[1]["name"]),
            )
            if item["crown"]
            else (None, None)
        )
        result[student_id] = {
            "hardest_name": hardest[2] if hardest else None,
            "hardest_points": hardest[0] if hardest else None,
            "crown_name": crown_entry["name"] if crown_entry else None,
            "crown_xp": crown_entry["xp"] if crown_entry else 0,
        }
    return result


async def _eligible_items(session):
    students = await _community_students(session)
    student_ids = [st.id for st in students]
    best_points, workout_count = await _aggregates(session, student_ids)

    students = [
        st
        for st in students
        if workout_count.get(st.id, 0) >= MIN_WORKOUTS
        and st.id not in EXCLUDE_USER_IDS
        and not (EXCLUDE_COACH_ROLE and st.role == "coach")
    ]
    student_ids = [st.id for st in students]

    trick_rows = await _trick_stats(session, student_ids)
    trick_stats = _aggregate_trick_logs(trick_rows)

    required_levels = {st.level for st in students} | {st.level + 1 for st in students}
    level_rows = await session.execute(
        select(LevelExperience).where(LevelExperience.level.in_(required_levels))
    )
    level_requirements = {item.level: item for item in level_rows.scalars().all()}

    items = [
        (
            st,
            best_points.get(st.id),
            workout_count.get(st.id, 0),
            trick_stats.get(st.id, {}),
        )
        for st in students
    ]
    return items, level_requirements


def _rank_map(items, sort_mode: str):
    ordered = sorted(items, key=lambda item: _sort_item(item, sort_mode), reverse=True)
    return {st.id: index for index, (st, _, _, _) in enumerate(ordered, start=1)}


def _age_category_ranks(items, sort_mode: str):
    """Ранги внутри возрастной категории.
    Для детей — внутри каждой подгруппы по User.title,
    для остальных — внутри всей категории."""
    ranks = {}
    for bucket in BUCKETS:
        group = [item for item in items if _bucket(item[0]) == bucket]
        if bucket == AGE_KIDS:
            by_title: dict[str, list] = {}
            for item in group:
                by_title.setdefault(item[0].title or "Новичок", []).append(item)
            for sub in by_title.values():
                sub.sort(key=lambda item: _sort_item(item, sort_mode), reverse=True)
                for index, (st, _, _, _) in enumerate(sub, start=1):
                    ranks[st.id] = index
        else:
            group.sort(key=lambda item: _sort_item(item, sort_mode), reverse=True)
            for index, (st, _, _, _) in enumerate(group, start=1):
                ranks[st.id] = index
    return ranks


def _short_bucket_label(bucket) -> str:
    return {
        AGE_KIDS: "5-7",
        AGE_TEENS: "8-17",
        AGE_ADULTS: "18+",
    }.get(bucket, "не указан")


def prize_items(
    user, age_exp_ranks, absolute_exp_ranks, age_score_ranks, absolute_score_ranks
):
    """Достижения для карточки профиля.

    Возвращает список словарей {"rank": int, "text": str}:
    - text — без префикса «N место», только описание зачёта;
    - если призов нет — пустой список (мотивацию подставит рендерер).
    """
    matches: List[AwardItem] = []

    # Без указанной даты рождения возрастная категория «не указан» —
    # в ней ранги бессмысленны (группа из 1-2 человек), награды не выдаём.
    if age_bucket(user.birth_date) is None:
        return matches

    # 1. Абсолютный зачёт • Опыт (EXP)
    rank = absolute_exp_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append({"rank": rank, "text": "Абсолютный зачёт • Опыт (EXP)"})

    # 2. Возрастной зачёт • Опыт (EXP)
    bucket = age_bucket(user.birth_date)
    rank = age_exp_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(
            {
                "rank": rank,
                "text": f"{_short_bucket_label(bucket)} • Опыт (EXP)",
            }
        )

    # 3. Абсолютный зачёт • Очки
    rank = absolute_score_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append({"rank": rank, "text": "Абсолютный зачёт • Очки"})

    # 4. Возрастной зачёт • Очки
    rank = age_score_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(
            {
                "rank": rank,
                "text": f"{_short_bucket_label(bucket)} • Очки",
            }
        )

    return matches


# =====================================================
# СНИМОК СООБЩЕСТВА (КЭШ)
# =====================================================


async def _get_community_snapshot(session: AsyncSession) -> dict:
    """Полный снимок сообщества: items, level_requirements и карты рангов.
    Тяжёлый расчёт делается один раз на TTL.
    """
    now = time.time()
    cached = _SNAPSHOT_CACHE.get("all")
    if cached and now - cached[0] < _SNAPSHOT_TTL:
        return cached[1]

    items, level_requirements = await _eligible_items(session)

    snapshot = {
        "items": items,
        "items_by_id": {item[0].id: item for item in items},
        "level_requirements": level_requirements,
        "age_exp": _age_category_ranks(items, "exp"),
        "abs_exp": _rank_map(items, "exp"),
        "age_score": _age_category_ranks(items, "score"),
        "abs_score": _rank_map(items, "score"),
    }
    _SNAPSHOT_CACHE["all"] = (now, snapshot)
    return snapshot


async def _get_ranks(session: AsyncSession, user_id: int) -> dict:
    snapshot = await _get_community_snapshot(session)
    return {
        "age_exp": snapshot["age_exp"].get(user_id),
        "abs_exp": snapshot["abs_exp"].get(user_id),
        "age_score": snapshot["age_score"].get(user_id),
        "abs_score": snapshot["abs_score"].get(user_id),
    }


# =====================================================
# СБОРКА КАРТОЧКИ
# =====================================================


def _calc_progress(user, level_requirements) -> float:
    next_reqs = level_requirements.get(user.level + 1)
    if not next_reqs:
        # Максимальный уровень (или данных нет) — показываем 100%.
        return 100.0
    cur_reqs = level_requirements.get(user.level)
    prev_xp = cur_reqs.required_xp if cur_reqs else 0
    return float(level_progress_percent(user.xp, prev_xp, next_reqs.required_xp))


async def build_profile_card_data(
    session: AsyncSession,
    user_id: int,
) -> ProfileCardData:
    snapshot = await _get_community_snapshot(session)
    item = snapshot["items_by_id"].get(user_id)

    if item is None:
        # Пользователь не попал в отфильтрованный список (мало тренировок,
        # тренер, исключён и т.д.) — собираем частичные данные.
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one_or_none()

        if user is None:
            return {
                "name": "Спортсмен",
                "level": 0,
                "progress": 0.0,
                "bp": 0.0,
                "age_category": "не указан",
                "status": "",
                "awards": [],
            }

        progress = _calc_progress(user, snapshot["level_requirements"])
        bucket = age_bucket(user.birth_date)

        # Пользователь вне рейтинга (мало тренировок и т.п.) — всё равно
        # показываем его реальные трюки и лучший результат, а не пустышку.
        trick_stats = _aggregate_trick_logs(await _trick_stats(session, [user.id]))
        tricks = trick_stats.get(user.id, {})
        best_points, _workout_count = await _aggregates(session, [user.id])

        return {
            "name": user.full_name or "Спортсмен",
            "level": user.level,
            "progress": progress,
            "bp": float(best_points.get(user.id) or 0.0),
            "age_category": SHORT_AGE_LABELS.get(bucket, "не указан"),
            "status": getattr(user, "custom_status", None) or "",
            "hardest_trick": tricks.get("hardest_name") or "",
            "hardest_trick_bp": float(tricks.get("hardest_points") or 0.0),
            "signature_trick": tricks.get("crown_name") or "",
            "signature_trick_exp": int(tricks.get("crown_xp") or 0),
            "awards": [],
        }

    user, best_points, workout_count, tricks = item

    progress = _calc_progress(user, snapshot["level_requirements"])
    bucket = age_bucket(user.birth_date)
    age_category = SHORT_AGE_LABELS.get(bucket, "не указан")

    awards = prize_items(
        user,
        snapshot["age_exp"],
        snapshot["abs_exp"],
        snapshot["age_score"],
        snapshot["abs_score"],
    )

    return {
        "name": user.full_name or "Спортсмен",
        "level": user.level,
        "progress": progress,
        "bp": float(best_points or 0.0),
        "age_category": age_category,
        "status": getattr(user, "custom_status", None) or "",
        "hardest_trick": tricks.get("hardest_name") or "",
        "hardest_trick_bp": float(tricks.get("hardest_points") or 0.0),
        "signature_trick": tricks.get("crown_name") or "",
        "signature_trick_exp": int(tricks.get("crown_xp") or 0),
        "awards": awards,
    }
