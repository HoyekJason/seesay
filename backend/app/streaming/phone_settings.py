"""The phone's settings, relayed between the app and the dashboard over the existing
`WS /ws/publish` connection (0.9.0). Nothing is stored in the database; the latest report is
kept in memory.

  phone     -> server  {"type": "settings", "settings": {...}}             on connect and after
                                                                           every change
  dashboard -> server  PUT /api/phone/settings {"changes": {...}}          (token required)
  server    -> phone   {"type": "settings.set", "id": "<id>", "changes": {...}}
  phone     -> server  {"type": "settings.applied", "id": "<id>", "settings": {...}}
                    or {"type": "settings.applied", "id": "<id>", "error": "..."}

The PUT waits for the phone's confirmation (at most APPLY_TIMEOUT_S) and answers with the
settings the phone now uses. Every report is published as a `phone.settings` event, so every
dashboard shows the same values. The access token is never part of the settings.
"""

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from app.core.events import EventBus

APPLY_TIMEOUT_S = 5.0
SendJson = Callable[[dict[str, Any]], Awaitable[None]]

# What the phone may report; anything else (and above all a token) is dropped.
REPORTED_KEYS = frozenset(
    {
        "questionLanguage",
        "pictureSize",
        "quality",
        "skipProcessing",
        "silenceMs",
        "micLevel",
        "maxQuestionMs",
        "voiceEnabled",
        "speechRate",
        "speechVolume",
        "obstacleWarnings",  # 0.11.0
        "arabicStyle",  # 0.13.2: standard | lebanese
    }
)


class PhoneNotConnectedError(RuntimeError):
    """No phone is streaming, so there is nobody to send the change to."""


class PhoneDidNotConfirmError(TimeoutError):
    """The phone did not confirm the change in time."""


class PhoneRefusedError(RuntimeError):
    """The phone answered with an error instead of applying the change."""


class PhoneSettingsHub:
    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._send: SendJson | None = None
        self._owner: object | None = None
        self.settings: dict[str, Any] | None = None
        self.reported_at: datetime | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    @property
    def connected(self) -> bool:
        return self._send is not None

    def attach(self, owner: object, send: SendJson) -> None:
        """The current phone connection (a newer one replaces it)."""
        self._owner, self._send = owner, send

    def detach(self, owner: object) -> None:
        if self._owner is owner:
            self._owner, self._send = None, None
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(PhoneNotConnectedError("the phone disconnected"))
            self._pending.clear()
            self._bus.publish("phone.settings", connected=False, settings=self.settings)

    async def notify(self, message: dict[str, Any]) -> None:
        """Send a message to the phone, if one is connected (obstacle warnings, 0.11.0). Never
        raises: a phone that just went away simply misses it."""
        send = self._send
        if send is None:
            return
        with contextlib.suppress(Exception):
            await send(message)

    def report(self, settings: Any) -> None:
        if not isinstance(settings, dict):
            return
        self.settings = {k: v for k, v in settings.items() if k in REPORTED_KEYS}
        self.reported_at = datetime.now(UTC)
        self._bus.publish("phone.settings", connected=self.connected, settings=self.settings)

    def applied(self, request_id: Any, settings: Any, error: Any) -> None:
        if isinstance(settings, dict):
            self.report(settings)
        future = self._pending.pop(str(request_id), None)
        if future is None or future.done():
            return
        if error:
            future.set_exception(PhoneRefusedError(str(error)[:200]))
        else:
            future.set_result(self.settings or {})

    async def request(
        self, changes: dict[str, Any], timeout_s: float | None = None
    ) -> dict[str, Any]:
        """Send the changes to the phone and wait for it to confirm; returns its settings."""
        send = self._send
        if send is None:
            raise PhoneNotConnectedError("no phone is connected")
        request_id = uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await send({"type": "settings.set", "id": request_id, "changes": changes})
            async with asyncio.timeout(timeout_s if timeout_s is not None else APPLY_TIMEOUT_S):
                return await future
        except TimeoutError as exc:
            raise PhoneDidNotConfirmError("the phone did not confirm in time") from exc
        finally:
            self._pending.pop(request_id, None)
            if not future.done():
                future.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await future
