# handlers/profile.py
#
# Хендлер команды /profile: собирает карточку профиля через
# services.profile_card + rendering.profile_overlay и отправляет картинкой.
#
# Логика доступа:
#   - /profile                     → свой профиль;
#   - /profile <user.id>           → чужой профиль, только если пишущий
#                                    является тренером этого спортсмена.

import asyncio
import io
import logging

from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, BufferedInputFile
from PIL import Image
from sqlalchemy import select

from database import async_session
from models import CoachStudent, User
from services.profile_card import build_profile_card_data
from rendering.profile_overlay import (
    generate_profile_overlay,
    WIDTH,
    HEIGHT,
)

logger = logging.getLogger(__name__)

router = Router()

ERROR_TEXT = "Не удалось собрать карточку профиля. Попробуйте позже."
NO_ACCESS_TEXT = "Просмотр чужих профилей недоступен."
NOT_A_NUMBER_TEXT = "Укажите ID числом."
BACKGROUND_COLOR = (10, 6, 20, 255)  # временный фон (позже заменим на картинку)


async def _is_allowed_to_view(
    session, viewer_telegram_id: int, target_user_id: int
) -> bool:
    """Свой профиль — можно; чужой — только своему тренеру."""
    viewer = (
        await session.execute(
            select(User).where(User.telegram_id == viewer_telegram_id)
        )
    ).scalar_one_or_none()
    if viewer is None:
        return False
    # Свой профиль: target может быть и telegram_id (голый /profile), и id из БД.
    if viewer.id == target_user_id or viewer.telegram_id == target_user_id:
        return True
    if viewer.role == "coach":
        link = (
            await session.execute(
                select(CoachStudent.id).where(
                    CoachStudent.coach_id == viewer.id,
                    CoachStudent.student_id == target_user_id,
                )
            )
        ).first()
        if link is not None:
            return True
    return False


async def render_profile_card(
    viewer_telegram_id: int,
    target_user_id: int,
) -> bytes | None:
    """Собирает PNG-карточку профиля. None — доступ запрещён."""
    async with async_session() as session:
        allowed = await _is_allowed_to_view(session, viewer_telegram_id, target_user_id)
        if not allowed:
            return None

        # target_user_id может быть telegram_id (голый /profile) или users.id
        # (/profile <N>). build_profile_card_data ищет строго по users.id,
        # поэтому разрешаем целевой ID в id из БД.
        resolved = (
            await session.execute(
                select(User.id).where(
                    (User.id == target_user_id) | (User.telegram_id == target_user_id)
                )
            )
        ).first()
        if resolved is None:
            return None
        db_user_id = resolved[0]

        data = await build_profile_card_data(session, db_user_id)

    # PIL синхронный — не блокируем event loop.
    overlay = await asyncio.to_thread(generate_profile_overlay, data)

    def _composite() -> bytes:
        buf = io.BytesIO()
        # Прозрачность сохраняем: RGB не нужен, PNG с альфа-каналом.
        overlay.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    return await asyncio.to_thread(_composite)


async def cmd_profile(message: Message) -> None:
    parts = (message.text or "").split()

    target_id: int | None = None
    if len(parts) >= 2:
        try:
            target_id = int(parts[1])
        except ValueError:
            await message.answer(NOT_A_NUMBER_TEXT)
            return

    viewer_id = message.from_user.id
    if target_id is None:
        target_id = viewer_id

    try:
        png_bytes = await render_profile_card(viewer_id, target_id)
    except Exception:
        logger.exception("profile card failed for user_id=%s", target_id)
        await message.answer(ERROR_TEXT)
        return

    if png_bytes is None:
        await message.answer(NO_ACCESS_TEXT)
        return

    await message.answer_document(
        BufferedInputFile(png_bytes, filename=f"profile_{target_id}.png")
    )


# /profile и /profile <user.id>
router.message.register(cmd_profile, F.text.regexp(r"^/profile(\s+\d+)?\s*$"))


async def render_mini_profile_card(
    viewer_telegram_id: int,
    target_user_id: int,
) -> bytes | None:
    """Собирает PNG-мини-карточку профиля (без блоков достижений/мотивации). None — доступ запрещён."""
    async with async_session() as session:
        allowed = await _is_allowed_to_view(session, viewer_telegram_id, target_user_id)
        if not allowed:
            return None

        resolved = (
            await session.execute(
                select(User.id).where(
                    (User.id == target_user_id) | (User.telegram_id == target_user_id)
                )
            )
        ).first()
        if resolved is None:
            return None
        db_user_id = resolved[0]

        data = await build_profile_card_data(session, db_user_id)

    overlay = await asyncio.to_thread(generate_profile_overlay, data, mini=True)

    def _composite() -> bytes:
        buf = io.BytesIO()
        overlay.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    return await asyncio.to_thread(_composite)


async def cmd_mini_profile(message: Message) -> None:
    parts = (message.text or "").split()

    target_id: int | None = None
    if len(parts) >= 2:
        try:
            target_id = int(parts[1])
        except ValueError:
            await message.answer(NOT_A_NUMBER_TEXT)
            return

    viewer_id = message.from_user.id
    if target_id is None:
        target_id = viewer_id

    try:
        png_bytes = await render_mini_profile_card(viewer_id, target_id)
    except Exception:
        logger.exception("mini profile card failed for user_id=%s", target_id)
        await message.answer(ERROR_TEXT)
        return

    if png_bytes is None:
        await message.answer(NO_ACCESS_TEXT)
        return

    await message.answer_document(
        BufferedInputFile(png_bytes, filename=f"mini_profile_{target_id}.png")
    )


# /mini_profile и /mini_profile <user.id>
router.message.register(cmd_mini_profile, F.text.regexp(r"^/mini_profile(\s+\d+)?\s*$"))


# =====================================================================
# Инлайн-кнопки профиля: «Получить мини-карточку» / «Получить карточку»
# =====================================================================

CARD_INFO_TEXT = (
    "Вы получили свою карточку на полупрозрачном фоне, "
    "теперь вы можете накладывать её на любую фотографию."
)


@router.callback_query(F.data == "profile_get_mini_card")
async def profile_get_mini_card(callback: CallbackQuery):
    """Мини-карточка профиля по инлайн-кнопке (та же логика, что /mini_profile)."""
    user_id = callback.from_user.id
    try:
        png_bytes = await render_mini_profile_card(user_id, user_id)
    except Exception:
        logger.exception("mini profile card failed for user_id=%s", user_id)
        await callback.message.answer(ERROR_TEXT)
        await callback.answer()
        return

    if png_bytes is None:
        await callback.answer(NO_ACCESS_TEXT, show_alert=True)
        return

    await callback.message.answer_document(
        BufferedInputFile(png_bytes, filename=f"mini_profile_{user_id}.png")
    )
    await callback.message.answer(CARD_INFO_TEXT)
    await callback.answer()


@router.callback_query(F.data == "profile_get_card")
async def profile_get_card(callback: CallbackQuery):
    """Полная карточка профиля по инлайн-кнопке (та же логика, что /profile)."""
    user_id = callback.from_user.id
    try:
        png_bytes = await render_profile_card(user_id, user_id)
    except Exception:
        logger.exception("profile card failed for user_id=%s", user_id)
        await callback.message.answer(ERROR_TEXT)
        await callback.answer()
        return

    if png_bytes is None:
        await callback.answer(NO_ACCESS_TEXT, show_alert=True)
        return

    await callback.message.answer_document(
        BufferedInputFile(png_bytes, filename=f"profile_{user_id}.png")
    )
    await callback.message.answer(CARD_INFO_TEXT)
    await callback.answer()


__all__ = ["router"]
