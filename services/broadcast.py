from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)

logger = logging.getLogger(__name__)


async def send_broadcast(
    bot: Bot,
    recipient_ids: Sequence[int],
    text: str,
) -> tuple[int, dict[str, int]]:
    sent = 0
    failures: Counter[str] = Counter()

    for recipient_id in recipient_ids:
        for attempt in range(3):
            try:
                await bot.send_message(recipient_id, text)
                sent += 1
                break
            except TelegramRetryAfter as error:
                if attempt == 2:
                    failures["rate_limited"] += 1
                    logger.warning("Broadcast delivery hit Telegram rate limit after retries")
                    break
                await asyncio.sleep(error.retry_after)
            except TelegramNetworkError:
                if attempt == 2:
                    failures["network_error"] += 1
                    logger.warning("Broadcast delivery failed after network retries")
                    break
                await asyncio.sleep(2 ** attempt)
            except TelegramForbiddenError:
                failures["blocked_or_not_started"] += 1
                logger.warning("Broadcast recipient cannot be contacted (blocked or never started bot)")
                break
            except TelegramBadRequest as error:
                failures["rejected"] += 1
                logger.warning("Telegram rejected a broadcast message: %s", error)
                break
            except TelegramAPIError:
                failures["telegram_error"] += 1
                logger.exception("Unexpected Telegram API error during broadcast")
                break

        await asyncio.sleep(0.05)

    return sent, dict(failures)
