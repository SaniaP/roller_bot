# Временный тест-скрипт: рендер карточек для диагностики
import asyncio
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image

from database import async_session
from services.profile_card import build_profile_card_data
from rendering.profile_overlay import generate_profile_overlay, WIDTH, HEIGHT

BACKGROUND_COLOR = (10, 6, 20, 255)


async def main():
    for uid in [101, 102]:
        async with async_session() as session:
            data = await build_profile_card_data(session, uid)
        print(uid, "->", {k: v for k, v in data.items() if k != "awards"})
        print("   awards:", data.get("awards"))
        overlay = generate_profile_overlay(data)
        base = Image.new("RGBA", (WIDTH, HEIGHT), BACKGROUND_COLOR)
        result = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        result.save(buf, format="PNG")
        with open(f"_profile_test_{uid}.png", "wb") as f:
            f.write(buf.getvalue())
        print("   saved _profile_test_%s.png" % uid)


asyncio.run(main())
