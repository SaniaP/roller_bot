import sys, os, io
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image
from database import async_session
from services.profile_card import build_profile_card_data
from rendering.profile_overlay import generate_profile_overlay, WIDTH, HEIGHT
import asyncio

BACKGROUND_COLOR = (10, 6, 20, 255)

async def main():
    for uid in [52, 37]:
        async with async_session() as session:
            data = await build_profile_card_data(session, uid)
        print(f'=== User {uid} ===')
        for k, v in data.items():
            if k != 'awards':
                print(f'  {k}: {str(v).encode("ascii", errors="replace").decode("ascii")}')
        print(f'  awards: {data.get("awards")}')

        overlay = generate_profile_overlay(data)
        base = Image.new("RGBA", (WIDTH, HEIGHT), BACKGROUND_COLOR)
        result = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        result.save(buf, format="PNG")
        with open(f"_profile_test_{uid}.png", "wb") as f:
            f.write(buf.getvalue())
        print(f'  saved _profile_test_{uid}.png')

asyncio.run(main())
