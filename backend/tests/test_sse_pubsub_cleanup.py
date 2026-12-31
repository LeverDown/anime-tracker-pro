import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

with patch("redis.Redis.ping", return_value=True):
    from routes.events import event_generator


def _make_request(disconnected_sequence):
    seq = list(disconnected_sequence)
    req = MagicMock()

    async def _is_disconnected():
        if seq:
            return seq.pop(0)
        return True

    req.is_disconnected = _is_disconnected
    return req


def test_sse_closes_pubsub_and_redis_on_disconnect_even_when_unsubscribe_errors():
    fake_pubsub = MagicMock()
    fake_pubsub.subscribe = AsyncMock()
    fake_pubsub.get_message = AsyncMock(return_value=None)
    fake_pubsub.unsubscribe = AsyncMock(side_effect=ConnectionError("Redis dropped"))
    fake_pubsub.close = AsyncMock()

    fake_redis = MagicMock()
    fake_redis.pubsub.return_value = fake_pubsub
    fake_redis.aclose = AsyncMock()

    req = _make_request([False, True])

    async def _run():
        with patch("routes.events.redis.from_url", return_value=fake_redis):
            gen = event_generator("Alice", req)
            chunk = await anext(gen)
            assert "keepalive" in chunk
            try:
                await anext(gen)
            except StopAsyncIteration:
                pass
            await gen.aclose()

    asyncio.run(_run())
    fake_pubsub.subscribe.assert_awaited_once_with("sse:alerts:Alice")
    fake_pubsub.unsubscribe.assert_awaited_once()
    fake_pubsub.close.assert_awaited_once()
    fake_redis.aclose.assert_awaited_once()


def test_sse_closes_pubsub_and_redis_when_subscribe_fails():
    fake_pubsub = MagicMock()
    fake_pubsub.subscribe = AsyncMock(side_effect=RuntimeError("subscribe failed"))
    fake_pubsub.unsubscribe = AsyncMock()
    fake_pubsub.close = AsyncMock()

    fake_redis = MagicMock()
    fake_redis.pubsub.return_value = fake_pubsub
    fake_redis.aclose = AsyncMock()

    req = _make_request([False])

    async def _run():
        with patch("routes.events.redis.from_url", return_value=fake_redis):
            gen = event_generator("Alice", req)
            chunks = [item async for item in gen]
            assert chunks == []

    asyncio.run(_run())
    fake_pubsub.unsubscribe.assert_awaited_once()
    fake_pubsub.close.assert_awaited_once()
    fake_redis.aclose.assert_awaited_once()
