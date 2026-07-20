"""WebSocket patch distribution."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Dict, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.sentinel_controller.db.redis_client import get_redis

logger = logging.getLogger(__name__)
router = APIRouter()


class PatchConnectionManager:
    def __init__(self):
        # domain -> set of websockets ("" means all domains)
        self.subscriptions: Dict[str, Set[WebSocket]] = {}
        self._listener_task: asyncio.Task | None = None
        self._started = False

    async def connect(self, websocket: WebSocket):
        await websocket.accept()

    def subscribe(self, websocket: WebSocket, domain: str):
        self.subscriptions.setdefault(domain, set()).add(websocket)

    def unsubscribe_all(self, websocket: WebSocket):
        for domain, sockets in list(self.subscriptions.items()):
            if websocket in sockets:
                sockets.discard(websocket)
            if not sockets:
                del self.subscriptions[domain]

    async def broadcast(self, domain: str, message: dict):
        payload = json.dumps(message, default=str)
        targets = set(self.subscriptions.get(domain, set())) | set(
            self.subscriptions.get("*", set())
        )
        dead = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.unsubscribe_all(ws)

    async def ensure_redis_listener(self):
        if self._started:
            return
        self._started = True
        self._listener_task = asyncio.create_task(self._redis_listen())

    async def _redis_listen(self):
        try:
            redis = await get_redis()
            pubsub = redis.pubsub()
            await pubsub.psubscribe("patches:*")
            logger.info("WebSocket hub subscribed to patches:*")
            async for message in pubsub.listen():
                if message is None:
                    continue
                if message.get("type") not in ("pmessage", "message"):
                    continue
                data = message.get("data")
                if not data or data == 1:
                    continue
                try:
                    if isinstance(data, bytes):
                        data = data.decode("utf-8")
                    payload = json.loads(data)
                    domain = payload.get("domain", "*")
                    await self.broadcast(domain, payload)
                except Exception as e:
                    logger.debug("Failed to fan-out patch message: %s", e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("Redis patch listener died: %s", e)
            self._started = False


manager = PatchConnectionManager()


@router.websocket("/patches")
async def patches_ws(websocket: WebSocket):
    """
    Subscribe to real-time patch deployments.

    Client protocol:
      {"action": "subscribe", "domain": "example.com"}  # or "*" for all
      {"action": "unsubscribe", "domain": "example.com"}
      {"action": "ping"}
    """
    await manager.connect(websocket)
    await manager.ensure_redis_listener()

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"error": "invalid_json"})
                continue

            action = msg.get("action")
            if action == "subscribe":
                domain = msg.get("domain", "*")
                manager.subscribe(websocket, domain)
                await websocket.send_json(
                    {"status": "subscribed", "domain": domain}
                )
            elif action == "unsubscribe":
                domain = msg.get("domain", "*")
                if domain in manager.subscriptions:
                    manager.subscriptions[domain].discard(websocket)
                await websocket.send_json(
                    {"status": "unsubscribed", "domain": domain}
                )
            elif action == "ping":
                await websocket.send_json({"status": "pong"})
            else:
                await websocket.send_json({"error": "unknown_action", "action": action})
    except WebSocketDisconnect:
        manager.unsubscribe_all(websocket)
    except Exception:
        manager.unsubscribe_all(websocket)
        raise
