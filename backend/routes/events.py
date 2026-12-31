import asyncio
import json
import logging
import os
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
import redis.asyncio as redis

from core.security import get_current_user
from core.settings import get_settings
from utils.cors import resolve_cors_origin

logger = logging.getLogger(__name__)
router = APIRouter()


async def event_generator(user_id: str, request: Request):
    redis_url = get_settings().redis_url
    redis_client = redis.from_url(redis_url, decode_responses=True)
    pubsub = redis_client.pubsub()
    channel = f"sse:alerts:{user_id}"

    keepalive_interval = int(os.getenv("SSE_KEEPALIVE_INTERVAL_SECONDS", 30))

    try:
        await pubsub.subscribe(channel)
        while True:
            if await request.is_disconnected():
                break

            # Wait for message with timeout for keepalive
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=keepalive_interval)

            if message is None:
                yield ": keepalive\n\n"
            else:
                data = message["data"]
                try:
                    payload = json.loads(data)
                    event_type = payload.get("event", "message")
                    event_data = payload.get("data", {})
                    yield f"event: {event_type}\ndata: {json.dumps(event_data)}\n\n"
                except json.JSONDecodeError:
                    yield f"data: {data}\n\n"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("SSE event stream error: %s", type(exc).__name__)
    finally:
        for step_name, closer in (
            ("unsubscribe", pubsub.unsubscribe),
            ("pubsub_close", pubsub.close),
            ("redis_close", redis_client.aclose),
        ):
            try:
                await closer()
            except Exception as close_exc:
                logger.debug("SSE cleanup (%s) skipped: %s", step_name, type(close_exc).__name__)

@router.get("/alerts")
async def sse_alerts(request: Request, current_user: str = Depends(get_current_user)):
    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",  # Disable buffering for Nginx if used
        "Vary": "Origin",
    }
    allowed_origin = resolve_cors_origin(request.headers.get("origin"))
    if allowed_origin:
        headers["Access-Control-Allow-Origin"] = allowed_origin
        headers["Access-Control-Allow-Credentials"] = "true"

    return StreamingResponse(
        event_generator(current_user, request),
        media_type="text/event-stream",
        headers=headers,
    )
