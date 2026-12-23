"""
Namuna: kategoriyalar va kitoblarni bazaga qo'shish uchun bir martalik skript.
Ishga tushirish:  python seed_data.py
"""
import asyncio

from database.engine import async_session, init_db
from services.mechanics_catalog import seed_mechanics_catalog


async def seed():
    await init_db()
    async with async_session() as session:
        sections = await seed_mechanics_catalog(session)
        await session.commit()
        print(f"✅ Mexanika katalogi tayyor. Bo'limlar soni={len(sections)}")


if __name__ == "__main__":
    asyncio.run(seed())
