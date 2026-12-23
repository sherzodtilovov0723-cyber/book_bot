from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, update

from database.engine import async_session
from database.models import MissingResourceRequest, MissingResourceStatus

CLAIM_TTL = timedelta(minutes=30)


async def claim_request(request_id: int, admin_id: int) -> MissingResourceRequest | None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    expired_before = now - CLAIM_TTL

    async with async_session() as session:
        result = await session.execute(
            update(MissingResourceRequest)
            .where(
                MissingResourceRequest.id == request_id,
                MissingResourceRequest.status == MissingResourceStatus.PENDING,
                or_(
                    MissingResourceRequest.claimed_by.is_(None),
                    MissingResourceRequest.claimed_at < expired_before,
                ),
            )
            .values(claimed_by=admin_id, claimed_at=now)
        )
        if result.rowcount != 1:
            await session.rollback()
            return None

        request = await session.get(MissingResourceRequest, request_id)
        await session.commit()
        return request


async def release_claim(request_id: int, admin_id: int) -> None:
    async with async_session() as session:
        await session.execute(
            update(MissingResourceRequest)
            .where(
                MissingResourceRequest.id == request_id,
                MissingResourceRequest.status == MissingResourceStatus.PENDING,
                MissingResourceRequest.claimed_by == admin_id,
            )
            .values(claimed_by=None, claimed_at=None)
        )
        await session.commit()


async def ignore_request(request_id: int) -> bool:
    async with async_session() as session:
        result = await session.execute(
            update(MissingResourceRequest)
            .where(
                MissingResourceRequest.id == request_id,
                MissingResourceRequest.status == MissingResourceStatus.PENDING,
            )
            .values(
                status=MissingResourceStatus.IGNORED,
                claimed_by=None,
                claimed_at=None,
            )
        )
        await session.commit()
        return result.rowcount == 1
