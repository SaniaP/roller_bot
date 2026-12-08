import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# запускать с корня: python -m scripts.set_birthdate
"""Устанавливает дату рождения пользователю.

Запуск:
  python -m scripts.set_birthdate
"""

import asyncio

from sqlalchemy import text

from database import async_session

# ============================================
# КОНФИГУРАЦИЯ (меняйте под задачу)
# ============================================
USER_ID = 91
BIRTH_DATE = "2001-07-31"


async def set_birthdate():
    async with async_session() as session:
        user = (
            await session.execute(
                text("SELECT id, full_name, birth_date FROM users WHERE id = :uid"),
                {"uid": USER_ID},
            )
        ).fetchone()

        if user is None:
            print(f"Пользователь id={USER_ID} не найден.")
            return

        await session.execute(
            text("UPDATE users SET birth_date = :bd WHERE id = :uid"),
            {"bd": BIRTH_DATE, "uid": USER_ID},
        )
        await session.commit()
        print(
            f"Пользователь id={USER_ID} ({user.full_name}): "
            f"дата рождения {user.birth_date} -> {BIRTH_DATE}."
        )


if __name__ == "__main__":
    asyncio.run(set_birthdate())