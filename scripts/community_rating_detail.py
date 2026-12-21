import os
import sys
import random
from datetime import date
from pathlib import Path

_here = os.path.dirname(os.path.abspath(__file__))
_root = _here
while _root != os.path.dirname(_root):
    if os.path.exists(os.path.join(_root, "models.py")):
        break
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)
os.chdir(_root)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import asyncio
from sqlalchemy import select
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from database import async_session
from models import LevelExperience, Trick, TrickLog
from handlers.coach.helpers import draw_progress_bar, level_progress_percent
from community_rating import (
    COMMUNITY_ID,
    MIN_WORKOUTS,
    AGE_ADULTS,
    AGE_KIDS,
    AGE_TEENS,
    _aggregates,
    _community_students,
    _sort_key,
    age_bucket,
    exact_age,
)

MOTIVATION_PHRASES = [
    "Большие победы начинаются с регулярных тренировок, так держать, чемпион!",
    "Каждый новый трюк — ещё один шаг к вершине! Не останавливайся!",
    "Настоящий герой не боится ошибок, он превращает их в опыт!",
    "Сегодня ты сильнее, чем вчера. Завтра станешь ещё лучше!",
    "Терпение, труд и немного магии — вот секрет больших достижений!",
    "Каждая тренировка приближает тебя к твоей большой победе!",
    "Не сравнивай себя с другими — соревнуйся с собой вчерашним!",
    "Даже самые сложные вершины покоряются тем, кто не сдаётся!",
    "Твой путь уникален, а твои возможности гораздо больше, чем ты думаешь!",
    "Продолжай творить, пробовать и удивлять! Твоя история героя только начинается!"
]

PRIZES = [
    {
        "rank": 1,
        "scope": "age",
        "age": AGE_ADULTS,
        "text": "Возрастной зачёт 18+ — Очки",
    },
    {
        "rank": 2,
        "scope": "absolute",
        "text": "Абсолютный зачёт — Опыт (EXP)",
    },
]

# Пользователи, которых нужно исключить из рейтинга (по id).
EXCLUDE_USER_IDS = {58}
# Исключать пользователей с ролью coach (тренеров), выступающих в рейтинге.
EXCLUDE_COACH_ROLE = True
# Трюк, который считается "подводящим" и пропускается при выборе коронного трюка.
EXCLUDE_CROWN_TRICK_ID = 117

AGE_LABELS = {
    AGE_KIDS: "Дети до 8 лет",
    AGE_TEENS: "8-17 лет",
    AGE_ADULTS: "18+ лет",
}
BUCKETS = (AGE_KIDS, AGE_TEENS, AGE_ADULTS, None)
OUTPUT_XLSX = Path(__file__).resolve().parent.parent / "community_rating_detail.xlsx"
OUTPUT_TXT = Path(__file__).resolve().parent.parent / "community_rating_detail.txt"


def _age_label(bucket):
    return AGE_LABELS.get(bucket, "не указана")


def _achievement_age_label(bucket):
    return {
        AGE_KIDS: "Дети до 8 лет",
        AGE_TEENS: "8-17 лет",
        AGE_ADULTS: "18+",
    }.get(bucket, "не указан")


def _bucket(user):
    bucket = age_bucket(user.birth_date)
    return bucket if bucket in BUCKETS else None


def _sort_item(item, sort_mode):
    user, best_points, workout_count, _ = item
    return _sort_key((user, best_points, workout_count), sort_mode)


async def _trick_stats(session, student_ids):
    if not student_ids:
        return {}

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
        item = stats.setdefault(
            student_id,
            {
                "hardest": None,
                "crown": {},
            },
        )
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
        crown_name = crown_entry["name"] if crown_entry else None
        crown_xp = crown_entry["xp"] if crown_entry else 0
        result[student_id] = {
            "hardest_name": hardest[2] if hardest else None,
            "hardest_points": hardest[0] if hardest else None,
            "crown_name": crown_name,
            "crown_xp": crown_xp,
        }
    return result


async def _eligible_items(session):
    students = await _community_students(session)
    student_ids = [st.id for st in students]
    best_points, workout_count = await _aggregates(session, student_ids)

    students = [
        st for st in students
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
        (st, best_points.get(st.id), workout_count.get(st.id, 0), trick_stats.get(st.id, {}))
        for st in students
    ]
    return items, level_requirements


def _rank_map(items, sort_mode):
    ordered = sorted(items, key=lambda item: _sort_item(item, sort_mode), reverse=True)
    return {st.id: index for index, (st, _, _, _) in enumerate(ordered, start=1)}


def _bucket_ranks(items, sort_mode):
    ranks = {}
    for bucket in BUCKETS:
        group = [item for item in items if _bucket(item[0]) == bucket]
        group.sort(key=lambda item: _sort_item(item, sort_mode), reverse=True)
        for index, (st, _, _, _) in enumerate(group, start=1):
            ranks[st.id] = index
    return ranks


def _age_category_ranks(items, sort_mode):
    """Ранги внутри возрастной категории.
    Для детей до 8 лет — внутри каждой подгруппы по User.title,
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


def _prize_lines(
    user,
    age_exp_ranks,
    absolute_exp_ranks,
    age_score_ranks,
    absolute_score_ranks,
):
    """Достижения в приоритетном порядке:
    1. Абсолютный зачёт • Опыт (EXP) — ТОП-3
    2. Возрастной зачёт (категория) • Опыт (EXP) — ТОП-3
    3. Абсолютный зачёт • Очки — ТОП-3
    4. Возрастной зачёт (категория) • Очки — ТОП-3
    """
    matches = []

    # 1. Абсолютный зачёт по опыту
    rank = absolute_exp_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(f"{rank} место — Абсолютный зачёт • Опыт (EXP)")

    # 2. Возрастной зачёт по опыту
    bucket = age_bucket(user.birth_date)
    rank = age_exp_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(
            f"{rank} место — {_achievement_age_label(bucket)} • Опыт (EXP)"
        )

    # 3. Абсолютный зачёт по очкам
    rank = absolute_score_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(f"{rank} место — Абсолютный зачёт • Очки")

    # 4. Возрастной зачёт по очкам
    rank = age_score_ranks.get(user.id)
    if rank is not None and rank <= 3:
        matches.append(
            f"{rank} место — {_achievement_age_label(bucket)} • Очки"
        )

    return matches if matches else [random.choice(MOTIVATION_PHRASES)]


def _make_row(
    user,
    best_points,
    workout_count,
    tricks,
    level_requirements,
    bucket_rank,
    absolute_rank,
    sort_mode,
    age_exp_ranks,
    absolute_exp_ranks,
    age_score_ranks,
    absolute_score_ranks,
):
    next_reqs = level_requirements.get(user.level + 1)
    if next_reqs:
        current_reqs = level_requirements.get(user.level)
        previous_xp = current_reqs.required_xp if current_reqs else 0
        percent = level_progress_percent(
            user.xp, previous_xp, next_reqs.required_xp
        )
        bar = draw_progress_bar(percent)[:10]
    else:
        percent = 100.0
        bar = "🏆 Максимальный уровень достигнут!"

    return {
        "id": user.id,
        "name": user.full_name or "Спортсмен",
        "level": user.level,
        "xp": user.xp,
        "age_bucket": _age_label(_bucket(user)),
        "bucket_key": _bucket(user),
        "user_title": user.title or "Новичок",
        "age": exact_age(user.birth_date),
        "birth_date": user.birth_date.isoformat() if user.birth_date else None,
        "percent": percent,
        "bar": bar,
        "best_points": best_points,
        "workouts": workout_count,
        "hardest_trick": tricks.get("hardest_name") or "—",
        "hardest_points": tricks.get("hardest_points"),
        "crown_trick": tricks.get("crown_name") or "—",
        "crown_xp": tricks.get("crown_xp") or 0,
        "bucket_rank": bucket_rank,
        "absolute_rank": absolute_rank,
        "sort_mode": sort_mode,
        "prize": _prize_lines(
            user,
            age_exp_ranks,
            absolute_exp_ranks,
            age_score_ranks,
            absolute_score_ranks,
        ),
    }


def _build_sheet(
    items,
    sort_mode,
    level_requirements,
    age_exp_ranks,
    absolute_exp_ranks,
    age_score_ranks,
    absolute_score_ranks,
):
    absolute_ranks = _rank_map(items, sort_mode)
    rows = []
    for bucket in BUCKETS:
        group = [item for item in items if _bucket(item[0]) == bucket]
        if bucket == AGE_KIDS:
            # Детская группа: сначала поタイトル (Новичок, затем Продвинутый),
            # внутри каждой подгруппы — по выбранной сортировке.
            by_title: dict[str, list] = {}
            for item in group:
                by_title.setdefault(item[0].title or "Новичок", []).append(item)
            ordered = []
            for t in sorted(by_title.keys()):
                sub = by_title[t]
                sub.sort(key=lambda item: _sort_item(item, sort_mode), reverse=True)
                ordered.extend(sub)
            group = ordered
        else:
            group.sort(key=lambda item: _sort_item(item, sort_mode), reverse=True)
        for index, (user, best_points, workout_count, tricks) in enumerate(group, start=1):
            rows.append(
                _make_row(
                    user,
                    best_points,
                    workout_count,
                    tricks,
                    level_requirements,
                    index,
                    absolute_ranks.get(user.id),
                    sort_mode,
                    age_exp_ranks,
                    absolute_exp_ranks,
                    age_score_ranks,
                    absolute_score_ranks,
                )
            )
    return rows


def _card_text(row):
    best_points = (
        f"{row['best_points']:.1f}" if row["best_points"] is not None else "—"
    )
    hardest = (
        f"{row['hardest_trick']} {row['hardest_points']:.1f} очков"
        if row["hardest_points"] is not None
        else "—"
    )
    crown = (
        f"{row['crown_trick']} ({row['crown_xp']:,} опыта)".replace(",", " ")
        if row["crown_trick"] != "—"
        else "—"
    )
    best_line = (
        f"Лучший результат: {best_points} очков"
        if row["best_points"] is not None
        else "Лучший результат: —"
    )
    return [
        f"{row['name']} {row['level']} уровень",
        row["bar"],
        f"Возрастная категория: {row['age_bucket']}",
        best_line,
        f"Количество тренировок: {row['workouts']}",
        f"Самый сложный трюк: {hardest}",
        f"Коронный трюк: {crown}",
    ] + row["prize"]


def _render_sheet(rows, title):
    lines = [title, "=" * len(title), ""]
    current_bucket = object()
    current_title = object()
    for row in rows:
        if row["age_bucket"] != current_bucket:
            current_bucket = row["age_bucket"]
            current_title = object()
            lines.append(row["age_bucket"])
            lines.append("")
        # Детская группа делится на подгруппы по User.title
        if row["bucket_key"] == AGE_KIDS:
            if row["user_title"] != current_title:
                current_title = row["user_title"]
                lines.append(f"  Подгруппа: {current_title}")
                lines.append("")
        lines.extend(_card_text(row))
        lines.append("")
    return lines


def _excel_values(row):
    birth_date = (
        date.fromisoformat(row["birth_date"]) if row["birth_date"] else None
    )
    prizes = row["prize"] + [""] * (4 - len(row["prize"]))
    return [
        row["id"],
        row["name"],
        row["level"],
        row["xp"],
        row["age_bucket"],
        birth_date,
        row["age"],
        row["bar"],
        round(row["percent"], 1),
        row["best_points"],
        row["workouts"],
        row["hardest_trick"],
        row["hardest_points"],
        row["crown_trick"],
        row["crown_xp"],
        row["bucket_rank"],
        row["absolute_rank"],
        prizes[0],
        prizes[1],
        prizes[2],
        prizes[3],
    ]


def _write_excel(path, sheets, total_users, bucket_counts):
    wb = Workbook()
    wb.remove(wb.active)

    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    header_alignment = Alignment(
        horizontal="center", vertical="center", wrap_text=True
    )
    thin_border = Border(
        left=Side(style="thin", color="B7B7B7"),
        right=Side(style="thin", color="B7B7B7"),
        top=Side(style="thin", color="B7B7B7"),
        bottom=Side(style="thin", color="B7B7B7"),
    )

    headers = [
        "ID",
        "Имя",
        "Уровень",
        "Опыт (XP)",
        "Возрастная категория",
        "Дата рождения",
        "Возраст, лет",
        "Прогресс-бар",
        "Прогресс, %",
        "Лучший результат, очки",
        "Количество тренировок",
        "Самый сложный трюк",
        "Очки самого сложного трюка",
        "Коронный трюк",
        "Опыт коронного трюка",
        "Место в категории",
        "Абсолютный рейтинг",
        "Достижение 1",
        "Достижение 2",
        "Достижение 3",
        "Достижение 4",
    ]
    widths = [8, 28, 10, 14, 22, 16, 14, 22, 14, 24, 24, 40, 28, 40, 24, 20, 22, 40, 40, 40, 40]

    summary = wb.create_sheet("Сводка", 0)
    summary.append(["Показатель", "Значение"])
    summary.append(["Сообщество", COMMUNITY_ID])
    summary.append(["MIN_WORKOUTS", MIN_WORKOUTS])
    summary.append(["Участников после фильтра", total_users])
    for label in (
        AGE_LABELS[AGE_KIDS],
        AGE_LABELS[AGE_TEENS],
        AGE_LABELS[AGE_ADULTS],
        "не указана",
    ):
        summary.append([label, bucket_counts.get(label, 0)])
    summary.append(["Всего", total_users])
    summary.append(["Самый сложный трюк", "Максимум calculated_points по TrickLog"])
    summary.append(["Коронный трюк", "Сумма calculated_xp по TrickLog"])
    summary.append(
        [
            "Призы",
            "1) Абсолютный EXP ТОП-3; 2) Возрастной EXP ТОП-3; 3) Абсолютный очки ТОП-3; 4) Возрастной очки ТОП-3",
        ]
    )
    summary.append(["Мотивация", "Случайная фраза, если приза нет"])
    for cell in summary[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 24

    for sheet_name, rows in sheets.items():
        ws = wb.create_sheet(sheet_name)
        ws.append(headers)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_alignment
            cell.border = thin_border

        for row in rows:
            ws.append(_excel_values(row))

        for row_index in range(2, len(rows) + 2):
            for col_index in range(1, len(headers) + 1):
                cell = ws.cell(row=row_index, column=col_index)
                cell.border = thin_border
                cell.alignment = Alignment(vertical="top")

        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = f"A1:V{len(rows) + 1}"

        for index, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(index)].width = width

        for row_index in range(2, len(rows) + 2):
            ws.cell(row=row_index, column=6).number_format = "YYYY-MM-DD"
            ws.cell(row=row_index, column=7).number_format = "0"
            ws.cell(row=row_index, column=9).number_format = "0.0"
            ws.cell(row=row_index, column=10).number_format = "0.0"
            ws.cell(row=row_index, column=13).number_format = "0.0"
            ws.cell(row=row_index, column=15).number_format = "#,##0"
            ws.cell(row=row_index, column=16).number_format = "0"
            ws.cell(row=row_index, column=17).number_format = "0"

    wb.save(path)


async def main():
    async with async_session() as session:
        items, level_requirements = await _eligible_items(session)

    age_score_ranks = _age_category_ranks(items, "score")
    absolute_exp_ranks = _rank_map(items, "exp")
    age_exp_ranks = _age_category_ranks(items, "exp")
    absolute_score_ranks = _rank_map(items, "score")

    bucket_counts = {}
    for user, _, _, _ in items:
        label = _age_label(_bucket(user))
        bucket_counts[label] = bucket_counts.get(label, 0) + 1

    sheets = {}
    out_lines = [
        f"Детальный рейтинг сообщества #{COMMUNITY_ID}",
        f"Фильтр: одобренные не-соло участники с закрытыми тренировками >= {MIN_WORKOUTS}",
        f"Участников: {len(items)}",
        "",
    ]

    for sort_mode, title, sheet_name in (
        ("exp", "РЕЙТИНГ ПО ОПЫТУ", "По опыту"),
        ("score", "РЕЙТИНГ ПО ОЧКАМ", "По очкам"),
    ):
        rows = _build_sheet(
            items,
            sort_mode,
            level_requirements,
            age_exp_ranks,
            absolute_exp_ranks,
            age_score_ranks,
            absolute_score_ranks,
        )
        sheets[sheet_name] = rows
        out_lines.extend(_render_sheet(rows, title))

    text = "\n".join(out_lines).rstrip() + "\n"
    print(text)
    OUTPUT_TXT.write_text(text, encoding="utf-8")
    _write_excel(OUTPUT_XLSX, sheets, len(items), bucket_counts)
    print(f"\nExcel: {OUTPUT_XLSX}")
    print(f"Текстовый лог: {OUTPUT_TXT}")


if __name__ == "__main__":
    asyncio.run(main())