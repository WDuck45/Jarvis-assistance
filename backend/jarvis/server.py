"""FastAPI + WebSocket local IPC server for the J.A.R.V.I.S. macOS HUD."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from jarvis.config import Settings, load_settings
from jarvis.orchestrator import JarvisOrchestrator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("jarvis.server")


class ConnectionManager:
    """Tracks connected HUD WebSocket clients and broadcasts events."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        message = json.dumps(payload)
        for ws in list(self._clients):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    manager = ConnectionManager()
    orchestrator = JarvisOrchestrator(settings=cfg, broadcast=manager.broadcast)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await orchestrator.start()
        try:
            yield
        finally:
            await orchestrator.stop()

    app = FastAPI(title="J.A.R.V.I.S. Backend", version="0.1.0", lifespan=lifespan)
    app.state.orchestrator = orchestrator
    app.state.manager = manager
    background_tasks: set[asyncio.Task[Any]] = set()

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "status": orchestrator.status_payload(),
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await manager.connect(ws)
        await ws.send_text(json.dumps(orchestrator.status_payload()))
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await ws.send_text(json.dumps({"type": "error", "message": "Invalid JSON"}))
                    continue

                msg_type = msg.get("type")
                if msg_type == "query":
                    text = str(msg.get("text", ""))
                    mode = msg.get("output_mode")
                    mode_val = mode if mode in ("text", "auditory") else None
                    task = asyncio.create_task(
                        orchestrator.handle_user_query(text, output_mode=mode_val)
                    )
                    background_tasks.add(task)
                    task.add_done_callback(background_tasks.discard)
                elif msg_type == "set_output_mode":
                    mode = msg.get("output_mode")
                    if mode in ("text", "auditory"):
                        await orchestrator.set_output_mode(mode)
                elif msg_type == "set_cloud_provider":
                    prov = msg.get("provider")
                    if prov in ("openai", "gemini"):
                        await orchestrator.set_cloud_provider(prov)
                elif msg_type == "confirmation_response":
                    req_id = str(msg.get("request_id", ""))
                    approved = bool(msg.get("approved", False))
                    orchestrator.resolve_confirmation(req_id, approved)
                elif msg_type == "stop_speaking":
                    await orchestrator.stop_speaking()
                elif msg_type == "trigger_listen":
                    await orchestrator.trigger_listen()
                elif msg_type == "clear_history":
                    await orchestrator.clear_history()
        except WebSocketDisconnect:
            manager.disconnect(ws)

    return app


def main() -> None:
    cfg = load_settings()
    app = create_app(cfg)
    uvicorn.run(
        app,
        host=cfg.jarvis_host,
        port=cfg.jarvis_port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
