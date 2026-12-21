from PIL import Image, ImageDraw, ImageFont
import os
import random

# =====================================================
# НАСТРОЙКИ И ПУТИ
# нужно будет настроить по аналогии с переключеним БД и токена
# =====================================================
# Файл лежит в rendering/, корень проекта — на уровень выше
_RENDERING_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(_RENDERING_DIR)

ICON_DIR = os.path.join(PROJECT_ROOT, "assets", "icons")
CUSTOM_FONT_DIR = os.path.join(PROJECT_ROOT, "assets", "fonts")

# Системные пути оставлены как fallback для локальной разработки
# (на Windows сработают, на Amvera — нет, но нам хватит CUSTOM_FONT_DIR)
WINDOWS_FONT_DIR = r"C:\Windows\Fonts"
LINUX_FONT_DIR = "/usr/share/fonts/truetype"

WIDTH = 874
HEIGHT = 1240

# =====================================================
# ПАЛИТРА И ПРОЗРАЧНОСТЬ (СОХРАНЕНЫ)
# =====================================================
GOLD = (255, 218, 132, 255)
BRIGHT_GOLD = (255, 235, 184, 255)
WHITE = (255, 248, 232, 255)
SOFT_WHITE = (210, 200, 220, 255)
BORDER = (225, 177, 82, 240)
ACCENT_GREEN = (75, 224, 168, 255)
ACCENT_BLUE = (77, 166, 255, 255)
MUTED = (139, 130, 153, 255)
# Цвет для подписей-пояснений: заметно светлее MUTED, но тише, чем WHITE
LABEL_COLOR = SOFT_WHITE

PANEL_ALPHA = 170
INNER_ALPHA = 170
AWARD_ALPHA = 170

PANEL_BG = (15, 8, 28, PANEL_ALPHA)
INNER_PANEL_BG = (30, 15, 45, INNER_ALPHA)
AWARD_BG = (45, 25, 55, AWARD_ALPHA)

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

TRAININGS_COUNT = 11
SIGNATURE_TRICK = "BACK SNAKE / BACK CROSS"
SIGNATURE_TRICK_EXP = 5949
HARDEST_TRICK = "HT SNAKE"
HARDEST_TRICK_BP = 24.5

# =====================================================
# ШРИФТЫ (ПУТИ АДАПТИРОВАНЫ ПОД AMVERA/LINUX)
# =====================================================
def _load_font(paths, size):
    for path in paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    raise FileNotFoundError(f"Не найден шрифт. Проверены пути: {paths}")


TITLE_FONT_PATHS = [
    os.path.join(CUSTOM_FONT_DIR, "ofont.ru_Century Schoolbook.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "georgiab.ttf"),
    os.path.join(LINUX_FONT_DIR, "msttcorefonts", "georgiab.ttf"),
]
NAME_FONT_PATHS = [
    os.path.join(CUSTOM_FONT_DIR, "georgiab.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "georgiab.ttf"),
    os.path.join(CUSTOM_FONT_DIR, "arialbd.ttf"),
]
TEXT_FONT_PATHS = [
    os.path.join(CUSTOM_FONT_DIR, "arial.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "arial.ttf"),
]
BOLD_FONT_PATHS = [
    os.path.join(CUSTOM_FONT_DIR, "arialbd.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "arialbd.ttf"),
]

# Шрифт для статуса (курсивный, в стиле имени/заголовка)
STATUS_FONT_PATHS = [
    os.path.join(CUSTOM_FONT_DIR, "georgiai.ttf"),
    os.path.join(CUSTOM_FONT_DIR, "ariali.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "georgiai.ttf"),
    os.path.join(WINDOWS_FONT_DIR, "ariali.ttf"),
    os.path.join(CUSTOM_FONT_DIR, "georgiab.ttf"),
]

FONT_TITLE = _load_font(TITLE_FONT_PATHS, 46)
FONT_SUBTITLE = _load_font(BOLD_FONT_PATHS, 22)
FONT_NAME = _load_font(NAME_FONT_PATHS, 60)
FONT_HEADING = _load_font(BOLD_FONT_PATHS, 26)
FONT_SMALL_LABEL = _load_font(BOLD_FONT_PATHS, 19)
FONT_INFO = _load_font(TEXT_FONT_PATHS, 24)
FONT_INFO_BOLD = _load_font(BOLD_FONT_PATHS, 26)
FONT_BIG_VALUE = _load_font(BOLD_FONT_PATHS, 46)
FONT_MEDIUM_VALUE = _load_font(BOLD_FONT_PATHS, 36)
FONT_FOOTER = _load_font(TEXT_FONT_PATHS, 23)

FONT_LABEL_SMALL = _load_font(BOLD_FONT_PATHS, 20)
FONT_TRICK_NOTE = _load_font(TEXT_FONT_PATHS, 21)


# =====================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================================
def _load_icon(name, size):
    path = os.path.join(ICON_DIR, name)
    if os.path.exists(path):
        icon = Image.open(path).convert("RGBA")
        return icon.resize((size, size), Image.Resampling.LANCZOS)
    print(f"Внимание: иконка {name} не найдена: {path}")
    return Image.new("RGBA", (size, size), (0, 0, 0, 0))


def _text_width(draw, text, font, stroke_width=0):
    box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    return box[2] - box[0]


def _fit_font(draw, text, paths, start_size, min_size, max_width, stroke_width=0):
    for size in range(start_size, min_size - 1, -1):
        font = _load_font(paths, size)
        if _text_width(draw, text, font, stroke_width) <= max_width:
            return font
    return _load_font(paths, min_size)


def _center_text(draw, text, y, font, fill, stroke_width=0,
                 stroke_fill=(0, 0, 0, 255), x_center=WIDTH // 2):
    box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    text_width = box[2] - box[0]
    x = x_center - text_width // 2
    draw.text((x, y), text, font=font, fill=fill,
              stroke_width=stroke_width, stroke_fill=stroke_fill)


def _center_text_tracked(draw, text, y, font, fill, stroke_width=0,
                         stroke_fill=(0, 0, 0, 255), x_center=WIDTH // 2,
                         tracking=0):
    chars = list(text)
    total_width = sum(draw.textlength(ch, font=font) for ch in chars)
    total_width += tracking * max(0, len(chars) - 1)
    x = x_center - total_width / 2
    for ch in chars:
        draw.text((x, y), ch, font=font, fill=fill,
                  stroke_width=stroke_width, stroke_fill=stroke_fill)
        x += draw.textlength(ch, font=font) + tracking


def _draw_progress(draw, x, y, width, height, percent):
    percent = max(0, min(100, float(percent)))
    draw.rounded_rectangle(
        (x, y, x + width, y + height),
        radius=height // 2,
        fill=(10, 5, 15, 220),
        outline=(180, 140, 80, 230),
        width=2
    )
    filled = int((width - 4) * percent / 100)
    if filled > 0:
        draw.rounded_rectangle(
            (x + 2, y + 2, x + 2 + filled, y + height - 2),
            radius=max(1, (height - 4) // 2),
            fill=(235, 180, 70, 255)
        )


def _wrap_by_width(draw, text, font, max_width):
    words = text.split()
    lines = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if _text_width(draw, candidate, font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _draw_status_right(overlay, draw, status, right_x, center_y, max_width):
    """
    Отрисовывает статус справа с золотым градиентом, тенью и тильдами по бокам.
    """
    status = status.strip()
    if not status:
        return

    # Тильды по бокам статуса (заменяют квадратики-звёздочки)
    tilde_font = _load_font(BOLD_FONT_PATHS, 30)
    tilde_char = "~"
    tb = draw.textbbox((0, 0), tilde_char, font=tilde_font, stroke_width=1)
    tilde_w = tb[2] - tb[0]
    tilde_h = tb[3] - tb[1]
    tilde_gap = 6
    side_reserve = (tilde_w + tilde_gap) * 2

    text_max_width = max(40, max_width - side_reserve)
    status_font = _fit_font(
        draw, status, STATUS_FONT_PATHS, 27, 14, text_max_width, stroke_width=1
    )

    bbox = draw.textbbox((0, 0), status, font=status_font, stroke_width=1)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    total_w = tw + side_reserve
    start_x = right_x - total_w

    # Вертикальное центрирование статуса
    text_y = center_y - th // 2 - bbox[1]
    text_x = start_x + tilde_w + tilde_gap

    # 1) Мягкая тень
    draw.text(
        (text_x, text_y + 2),
        status,
        font=status_font,
        fill=(15, 8, 28, 170),
        stroke_width=1,
        stroke_fill=(15, 8, 28, 170),
    )

    # 2) Золотой градиент по маске
    pad = 3
    w = tw + pad * 2
    h = th + pad * 2

    mask = Image.new("L", (w, h), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.text(
        (pad - bbox[0], pad - bbox[1]),
        status,
        font=status_font,
        fill=255,
        stroke_width=1,
        stroke_fill=255,
    )

    grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for row in range(h):
        t = row / max(1, h - 1)
        r = int(BRIGHT_GOLD[0] * (1 - t) + GOLD[0] * t)
        g = int(BRIGHT_GOLD[1] * (1 - t) + GOLD[1] * t)
        b = int(BRIGHT_GOLD[2] * (1 - t) + GOLD[2] * t)
        gdraw.line((0, row, w, row), fill=(r, g, b, 255))

    overlay.paste(grad, (text_x - pad + bbox[0], text_y - pad + bbox[1]), mask)

    # 3) Тильды слева и справа
    tilde_y = center_y - tilde_h // 2 - tb[1]
    left_tilde_x = start_x
    right_tilde_x = right_x - tilde_w

    for tx in (left_tilde_x, right_tilde_x):
        # тень
        draw.text(
            (tx, tilde_y + 2), tilde_char, font=tilde_font,
            fill=(15, 8, 28, 170),
            stroke_width=1, stroke_fill=(15, 8, 28, 170),
        )
        # золото
        draw.text(
            (tx, tilde_y), tilde_char, font=tilde_font,
            fill=BRIGHT_GOLD,
            stroke_width=1, stroke_fill=(120, 80, 30, 200),
        )


# =====================================================
# ГЛАВНАЯ ФУНКЦИЯ
# =====================================================
def generate_profile_overlay(athlete_data: dict) -> Image.Image:
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # --- ВНЕШНЯЯ ДВОЙНАЯ РАМКА ---
    draw.rounded_rectangle(
        (24, 24, WIDTH - 24, HEIGHT - 24),
        radius=42,
        fill=PANEL_BG,
        outline=BRIGHT_GOLD,
        width=4
    )
    draw.rounded_rectangle(
        (38, 38, WIDTH - 38, HEIGHT - 38),
        radius=34,
        outline=(255, 220, 150, 100),
        width=2
    )

    # --- ШАПКА: бренд слева ---
    brand = "ROLLER HEROES"
    brand_font = _fit_font(draw, brand, TITLE_FONT_PATHS, 44, 28, 430, 2)
    draw.text((72, 72), brand, font=brand_font, fill=GOLD,
              stroke_width=2, stroke_fill=(20, 10, 30, 255))

    # --- ПРОФИЛЬ ИГРОКА (временно скрыт) ---
    # profile_label = "ПРОФИЛЬ ИГРОКА"
    # pl_font = _fit_font(draw, profile_label, BOLD_FONT_PATHS, 20, 14, 250, 1)
    # pl_w = _text_width(draw, profile_label, pl_font, 1)
    # draw.text((WIDTH - 72 - pl_w, 82), profile_label, font=pl_font,
    #           fill=SOFT_WHITE, stroke_width=1, stroke_fill=(0, 0, 0, 200))

    # --- ИМЯ ---
    athlete_name = str(athlete_data["name"])
    name_font = _fit_font(draw, athlete_name, NAME_FONT_PATHS, 60, 34,
                          WIDTH - 150, 2)
    draw.text((72, 132), athlete_name, font=name_font, fill=WHITE,
              stroke_width=2, stroke_fill=(25, 10, 30, 255))

    # --- БЕЙДЖ УРОВНЯ ---
    level_text = f'LVL {athlete_data["level"]}'
    badge_font = _load_font(BOLD_FONT_PATHS, 24)
    badge_w = _text_width(draw, level_text, badge_font) + 36
    badge_h = 40
    badge_x, badge_y = 72, 214
    draw.rounded_rectangle(
        (badge_x, badge_y, badge_x + badge_w, badge_y + badge_h),
        radius=12, fill=GOLD
    )
    draw.text(
        (badge_x + 18, badge_y + 7), level_text,
        font=badge_font, fill=(24, 16, 30, 255)
    )

    # --- РАЗДЕЛИТЕЛЬ (объявлен заранее — нужен для позиционирования статуса) ---
    line_y = 276

    # --- СТАТУС (СПРАВА ОТ БЕЙДЖА, ЕСЛИ УСТАНОВЛЕН) ---
    # Опущен на 50% от центра бейджа к линии-разделителю
    status = str(athlete_data.get("status") or "").strip()
    if status:
        badge_center_y = badge_y + badge_h // 2 + 4
        status_center_y = badge_center_y + (line_y - badge_center_y) // 2
        status_max_width = (WIDTH - 72) - (badge_x + badge_w) - 24
        if status_max_width > 80:
            _draw_status_right(
                overlay, draw, status,
                right_x=WIDTH - 72,
                center_y=status_center_y,
                max_width=status_max_width
            )

    draw.line((72, line_y, WIDTH - 72, line_y), fill=BRIGHT_GOLD, width=2)

    # --- ПРОГРЕСС УРОВНЯ ---
    progress_top = 296
    draw.text((72, progress_top), "ПРОГРЕСС УРОВНЯ",
              font=FONT_SMALL_LABEL, fill=GOLD)

    progress_percent = max(0, min(100, float(athlete_data["progress"])))
    pct_text = f"{int(progress_percent)}%"
    pct_w = _text_width(draw, pct_text, FONT_SMALL_LABEL)
    draw.text((WIDTH - 72 - pct_w, progress_top), pct_text,
              font=FONT_SMALL_LABEL, fill=WHITE)

    _draw_progress(draw, 72, progress_top + 32, WIDTH - 144, 22,
                   progress_percent)

    # --- КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ ---
    metrics_top = 388
    draw.text((72, metrics_top), "КЛЮЧЕВЫЕ ПОКАЗАТЕЛИ",
              font=FONT_SMALL_LABEL, fill=GOLD)

    box_top = metrics_top + 32
    box_h = 108
    gap = 16
    col_w = (WIDTH - 144 - gap) // 2

    # Левая колонка: лучший результат
    draw.rounded_rectangle(
        (72, box_top, 72 + col_w, box_top + box_h),
        radius=16, fill=INNER_PANEL_BG, outline=(145, 120, 185, 110), width=2
    )
    draw.text((92, box_top + 18), str(athlete_data["bp"]),
              font=FONT_MEDIUM_VALUE, fill=GOLD)
    draw.text((92, box_top + 74), "ЛУЧШИЙ РЕЗУЛЬТАТ · ОЧКИ",
              font=FONT_LABEL_SMALL, fill=LABEL_COLOR)

    # Правая колонка: возрастная категория
    right_x = 72 + col_w + gap
    draw.rounded_rectangle(
        (right_x, box_top, right_x + col_w, box_top + box_h),
        radius=16, fill=INNER_PANEL_BG, outline=(145, 120, 185, 110), width=2
    )
    draw.text((right_x + 20, box_top + 18),
              str(athlete_data["age_category"]),
              font=FONT_MEDIUM_VALUE, fill=ACCENT_GREEN)
    draw.text((right_x + 20, box_top + 74), "ВОЗРАСТНАЯ КАТЕГОРИЯ",
              font=FONT_LABEL_SMALL, fill=LABEL_COLOR)

    # --- HT SNAKE (самый сложный трюк) ---
    hardest_trick = athlete_data.get("hardest_trick", HARDEST_TRICK)
    hardest_bp = athlete_data.get("hardest_trick_bp", HARDEST_TRICK_BP)

    trick1_top = box_top + box_h + 18
    trick1_h = 86
    draw.rounded_rectangle(
        (72, trick1_top, WIDTH - 72, trick1_top + trick1_h),
        radius=16, fill=INNER_PANEL_BG, outline=(145, 120, 185, 110), width=2
    )
    draw.text((92, trick1_top + 16), hardest_trick,
              font=FONT_INFO_BOLD, fill=WHITE)
    draw.text((92, trick1_top + 50), "самый сложный трюк · очки",
              font=FONT_TRICK_NOTE, fill=LABEL_COLOR)

    hardest_val_str = f"{hardest_bp}"
    hv_font = _load_font(BOLD_FONT_PATHS, 34)
    hv_w = _text_width(draw, hardest_val_str, hv_font)
    draw.text((WIDTH - 92 - hv_w, trick1_top + 24), hardest_val_str,
              font=hv_font, fill=ACCENT_BLUE)

    # --- BACK SNAKE / BACK CROSS (уменьшен по высоте) ---
    signature_trick = athlete_data.get("signature_trick", SIGNATURE_TRICK)
    signature_exp = athlete_data.get("signature_trick_exp", SIGNATURE_TRICK_EXP)

    trick2_top = trick1_top + trick1_h + 14
    trick2_h = 100   # было 126 → −20%
    draw.rounded_rectangle(
        (72, trick2_top, WIDTH - 72, trick2_top + trick2_h),
        radius=16, fill=INNER_PANEL_BG, outline=(145, 120, 185, 110), width=2
    )

    # Заголовок слева
    draw.text((92, trick2_top + 14), signature_trick,
              font=FONT_INFO_BOLD, fill=WHITE)

    # Цифра справа — 34pt (как 24.5), по центру блока по вертикали
    exp_str = f"{signature_exp}"
    exp_font = _load_font(BOLD_FONT_PATHS, 34)   # было 42
    exp_w = _text_width(draw, exp_str, exp_font)
    eb = draw.textbbox((0, 0), exp_str, font=exp_font)
    eh = eb[3] - eb[1]
    exp_y = trick2_top + (trick2_h - eh) // 2 - eb[1]
    draw.text((WIDTH - 92 - exp_w, exp_y), exp_str,
              font=exp_font, fill=GOLD)

    # Подпись (подняли с +80 до +60 под новую высоту)
    draw.text((92, trick2_top + 60), "главный источник опыта • сумма",
              font=FONT_TRICK_NOTE, fill=LABEL_COLOR)

    # --- ДОСТИЖЕНИЯ / МОТИВАЦИЯ ---
    content_top = trick2_top + trick2_h + 34
    awards = athlete_data.get("awards") or []

    if awards:
        draw.text((72, content_top), "ДОСТИЖЕНИЯ",
                  font=FONT_HEADING, fill=GOLD)

        row_y = content_top + 48
        row_height = 58
        row_gap = 10
        bottom_limit = 1120  # футер на 1150, запас ~30px

        sorted_awards = sorted(awards, key=lambda item: item["rank"])

        for award in sorted_awards:
            if row_y + row_height > bottom_limit:
                break

            # Подблок достижения
            draw.rounded_rectangle(
                (72, row_y, WIDTH - 72, row_y + row_height),
                radius=14, fill=AWARD_BG,
                outline=(145, 120, 185, 110), width=2
            )

            # Медаль
            medal_size = 36
            medal_file = f"medal_{award['rank']}.png"
            icon_medal = _load_icon(medal_file, medal_size)
            medal_x = 88
            medal_y = row_y + (row_height - medal_size) // 2

            if icon_medal.getbbox() is not None:
                overlay.paste(icon_medal, (medal_x, medal_y), icon_medal)
            else:
                fill_col = GOLD if award["rank"] == 1 else (184, 191, 209, 255)
                draw.ellipse(
                    (medal_x, medal_y, medal_x + medal_size, medal_y + medal_size),
                    fill=fill_col
                )
                num_font = _load_font(BOLD_FONT_PATHS, 17)
                num_w = _text_width(draw, str(award["rank"]), num_font)
                draw.text(
                    (medal_x + (medal_size - num_w) // 2,
                     medal_y + (medal_size - 20) // 2),
                    str(award["rank"]), font=num_font,
                    fill=(24, 16, 30, 255)
                )

            # Текст достижения — без «N место», шрифтом заголовка,
            # по центру по вертикали относительно медали
            text = str(award.get("text", ""))
            text_font = _fit_font(
                draw, text, BOLD_FONT_PATHS, 21, 13,
                WIDTH - 72 - (medal_x + medal_size + 16) - 20, 0
            )
            text_x = medal_x + medal_size + 16
            bbox = draw.textbbox((0, 0), text, font=text_font)
            text_h = bbox[3] - bbox[1]
            text_y = row_y + (row_height - text_h) // 2 - bbox[1]
            draw.text((text_x, text_y), text,
                      font=text_font, fill=WHITE)

            row_y += row_height + row_gap

    else:
        # Нет достижений → сразу «ТВОЙ ПУТЬ ГЕРОЯ», без слова ДОСТИЖЕНИЯ
        phrase = random.choice(MOTIVATION_PHRASES)
        box_top_m = content_top + 4
        box_bottom_m = 1060
        box_h = box_bottom_m - box_top_m

        draw.rounded_rectangle(
            (72, box_top_m, WIDTH - 72, box_bottom_m),
            radius=20, fill=AWARD_BG,
            outline=(145, 120, 185, 110), width=2
        )

        # Заголовок: +28 → +34 (на 6 px ниже)
        _center_text(draw, "ТВОЙ ПУТЬ ГЕРОЯ", box_top_m + 34,
                     FONT_HEADING, GOLD, 2, (0, 0, 0, 200))
        # Разделитель: +76 → +82 (следует за заголовком)
        draw.line((WIDTH // 2 - 150, box_top_m + 82,
                   WIDTH // 2 + 150, box_top_m + 82),
                  fill=BRIGHT_GOLD, width=2)

        phrase_font = _load_font(BOLD_FONT_PATHS, 24)
        lines = _wrap_by_width(draw, phrase, phrase_font, WIDTH - 144 - 70)
        line_height = 38
        total_height = len(lines) * line_height
        # База +105 → +100, резерв 125 → 131 (учитывает сдвиг заголовка/разделителя)
        phrase_y = box_top_m + 100 + max(
            0, (box_h - 131 - total_height) // 2
        )
        for index, line in enumerate(lines):
            _center_text(draw, line, phrase_y + index * line_height,
                         phrase_font, WHITE, 1, (0, 0, 0, 180))

    # --- ПОДВАЛ (увеличен на ~15%, текст отцентрован по иконкам) ---
    social_y = 1150
    social_font = FONT_FOOTER
    inst_text = "roller_heroes"
    tg_text = "roller_heroes_bot"

    inst_icon_size = 29
    tg_icon_size = 29
    gap = 9
    group_gap = 29

    inst_width = _text_width(draw, inst_text, social_font)
    tg_width = _text_width(draw, tg_text, social_font)
    total_width = (
        inst_icon_size + gap + inst_width + group_gap
        + tg_icon_size + gap + tg_width
    )
    start_x = (WIDTH - total_width) // 2

    def _text_y_centered(text, font, icon_top, icon_size):
        """Возвращает y для draw.text, чтобы текст был по центру иконки."""
        b = draw.textbbox((0, 0), text, font=font)
        text_h = b[3] - b[1]
        return icon_top + (icon_size - text_h) // 2 - b[1]

    # --- Instagram ---
    ix = start_x
    draw.rounded_rectangle(
        (ix, social_y, ix + inst_icon_size, social_y + inst_icon_size),
        radius=7, outline=GOLD, width=2
    )
    draw.ellipse(
        (ix + 7, social_y + 7, ix + 22, social_y + 22),
        outline=GOLD, width=2
    )
    draw.ellipse(
        (ix + 21, social_y + 5, ix + 25, social_y + 9),
        fill=GOLD
    )
    inst_text_y = _text_y_centered(inst_text, social_font, social_y, inst_icon_size)
    draw.text(
        (ix + inst_icon_size + gap, inst_text_y), inst_text,
        font=social_font, fill=WHITE
    )

    # --- Telegram ---
    tx = ix + inst_icon_size + gap + inst_width + group_gap
    draw.polygon(
        [
            (tx, social_y + 9),
            (tx + 29, social_y + 1),
            (tx + 24, social_y + 27),
            (tx + 16, social_y + 20),
            (tx + 10, social_y + 24),
            (tx + 12, social_y + 15),
        ],
        fill=GOLD
    )
    draw.line(
        (tx + 12, social_y + 15, tx + 24, social_y + 6),
        fill=(75, 45, 25, 255), width=2
    )
    tg_text_y = _text_y_centered(tg_text, social_font, social_y, tg_icon_size)
    draw.text(
        (tx + tg_icon_size + gap, tg_text_y), tg_text,
        font=social_font, fill=WHITE
    )

    return overlay