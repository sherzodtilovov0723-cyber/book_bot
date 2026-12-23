from __future__ import annotations

import logging

from sqlalchemy import or_, select

from database.engine import async_session
from database.models import Channel, RawContent
from services.classification.classifier import classify_raw_content
from services.mechanics_catalog import seed_mechanics_catalog, sync_raw_content_catalog

logger = logging.getLogger(__name__)


async def classify_pending_resources(
    *,
    batch_size: int = 250,
    reclassify_uncategorized: bool = False,
) -> int:
    """Classify unprocessed resources and optionally retry uncategorized ones."""
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")

    processed = 0
    processed_ids: set[int] = set()
    while True:
        async with async_session() as session:
            await seed_mechanics_catalog(session)
            selection = select(RawContent, Channel).join(
                Channel, Channel.id == RawContent.channel_id
            )
            if reclassify_uncategorized:
                selection = selection.where(
                    or_(
                        RawContent.is_classified.is_(False),
                        RawContent.subject_category == "Uncategorized",
                    )
                )
            else:
                selection = selection.where(RawContent.is_classified.is_(False))
            if processed_ids:
                selection = selection.where(~RawContent.id.in_(processed_ids))
            resources = (
                await session.execute(
                    selection.order_by(RawContent.id).limit(batch_size)
                )
            ).all()
            if not resources:
                await session.commit()
                return processed

            for resource, channel in resources:
                processed_ids.add(resource.id)
                classify_raw_content(resource)
                await sync_raw_content_catalog(session, resource, channel)
                if reclassify_uncategorized:
                    resource.is_classified = True
            await session.commit()
            processed += len(resources)

        logger.info("Classified channel resources: batch=%s total=%s", len(resources), processed)
