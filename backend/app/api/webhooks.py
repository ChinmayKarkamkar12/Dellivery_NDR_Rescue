"""Webhooks from the TMS."""

import hmac

from fastapi import APIRouter, HTTPException, Request, status
from redis.exceptions import RedisError

from app.core.logging import get_logger
from app.core.settings import Settings
from app.workers.wake import WakeSignal

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
logger = get_logger(__name__)


@router.post("/tms/{token}", status_code=status.HTTP_202_ACCEPTED)
async def tms_webhook(token: str, request: Request) -> None:
    """Something changed in the TMS, so look now.

    The TMS doesn't sign its webhooks. So the URL holds a secret, and the body is ignored: the
    poller reads the NDRs from the TMS itself. A forged call can only cause an early look.
    """
    settings: Settings = request.app.state.settings
    expected = settings.tms_webhook_token
    if (
        expected is None
        or settings.tms_api_key is None
        or not hmac.compare_digest(token.encode(), expected.get_secret_value().encode())
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    account_ref = request.app.state.cipher.api_key_hash(settings.tms_api_key.get_secret_value())
    try:
        await WakeSignal(request.app.state.redis, account_ref).send()
    except RedisError as error:
        logger.error("tms_webhook_not_passed_on", error=type(error).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE) from None
