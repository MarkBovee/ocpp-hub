"""The history of finished charges: kept in memory, saved to Home Assistant's storage, never truncated."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .core.model import ChargeMemory, ChargeSession, LimitMemory
from .core.raedian import PlanWindow

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.sessions"
# A save is delayed a few seconds so that a burst of events becomes one write; unload saves at once.
SAVE_DELAY_S = 5.0


class SessionStore:
    """Every finished charge of every charger, oldest first. A charge is about 300 bytes, so no limit is needed."""

    # Keep the storage handle; nothing is read until async_load.
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._sessions: list[ChargeSession] = []

    # Read the saved history. A record that cannot be read is skipped with a warning, so one damaged entry does not
    # cost the owner the rest of the history.
    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        loaded: list[ChargeSession] = []
        for record in stored.get("sessions", []):
            try:
                loaded.append(ChargeSession.from_dict(record))
            except KeyError, TypeError, ValueError:
                _LOGGER.warning("Skipping an unreadable charge record in the session history")
        self._sessions = loaded

    # Add a finished charge and schedule a save.
    def add(self, session: ChargeSession) -> None:
        self._sessions.append(session)
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # Save now; used when the entry unloads so that nothing waits in the delay.
    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # The history as the JSON that is written.
    def _data(self) -> dict[str, Any]:
        return {"sessions": [session.to_dict() for session in self._sessions]}

    # The charges of one charger, or of all, newest first; `limit` keeps only the newest ones.
    def newest_first(self, cp_id: str | None = None, limit: int | None = None) -> list[ChargeSession]:
        chosen = [s for s in reversed(self._sessions) if cp_id is None or s.cp_id == cp_id]
        return chosen if limit is None else chosen[:limit]

    # How many charges one charger, or all, have in the history.
    def count(self, cp_id: str | None = None) -> int:
        return sum(1 for s in self._sessions if cp_id is None or s.cp_id == cp_id)


LIMITS_STORAGE_KEY = f"{DOMAIN}.limits"


class LimitStore:
    """The limits of each charger (the hub's and the vendor's), so they show again after a restart of Home Assistant."""

    # Keep the storage handle; nothing is read until async_load.
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, LIMITS_STORAGE_KEY)
        self._limits: dict[str, LimitMemory] = {}

    # Read the saved limits. A record that cannot be read is skipped with a warning.
    async def async_load(self) -> dict[str, LimitMemory]:
        stored = await self._store.async_load()
        records = stored.get("limits") if isinstance(stored, dict) else None
        for cp_id, record in records.items() if isinstance(records, dict) else []:
            try:
                self._limits[cp_id] = LimitMemory.from_dict(record)
            except KeyError, TypeError, ValueError, AttributeError:
                _LOGGER.warning("Skipping an unreadable limit record in storage")
        return dict(self._limits)

    # Keep the limits of one charger and schedule a save; an empty memory removes the charger.
    def update(self, cp_id: str, memory: LimitMemory) -> None:
        if memory.empty:
            self._limits.pop(cp_id, None)
        else:
            self._limits[cp_id] = memory
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # Save now; used when the entry unloads.
    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # The limits as the JSON that is written.
    def _data(self) -> dict[str, Any]:
        return {"limits": {cp_id: memory.to_dict() for cp_id, memory in self._limits.items()}}


CHARGES_STORAGE_KEY = f"{DOMAIN}.charges"


class ChargeStore:
    """The running charges and the energy register of each charger, so both survive a restart of Home Assistant."""

    # Keep the storage handle; nothing is read until async_load.
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, CHARGES_STORAGE_KEY)
        self._charges: dict[str, ChargeMemory] = {}

    # Read the saved charges. A record that cannot be read is skipped with a warning.
    async def async_load(self) -> dict[str, ChargeMemory]:
        stored = await self._store.async_load()
        records = stored.get("chargers") if isinstance(stored, dict) else None
        for cp_id, record in records.items() if isinstance(records, dict) else []:
            try:
                self._charges[cp_id] = ChargeMemory.from_dict(record)
            except KeyError, TypeError, ValueError, AttributeError:
                _LOGGER.warning("Skipping an unreadable charge record in storage")
        return dict(self._charges)

    # The memory of one charger as it was last stored or updated, or None.
    def remembered(self, cp_id: str) -> ChargeMemory | None:
        return self._charges.get(cp_id)

    # Forget the stored register of one charger and keep its running charges.
    def forget_register(self, cp_id: str) -> None:
        memory = self._charges.get(cp_id)
        if memory is not None:
            self.update(cp_id, ChargeMemory(charges=memory.charges))

    # Keep the charges of one charger and schedule a save; an empty memory removes the charger.
    def update(self, cp_id: str, memory: ChargeMemory) -> None:
        if memory.empty:
            self._charges.pop(cp_id, None)
        else:
            self._charges[cp_id] = memory
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # Save now; used when the entry unloads.
    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # The charges as the JSON that is written.
    def _data(self) -> dict[str, Any]:
        return {"chargers": {cp_id: memory.to_dict() for cp_id, memory in self._charges.items()}}


PLAN_STORAGE_KEY = f"{DOMAIN}.plan"


class PlanStore:
    """The plan of each charger (windows per weekday), so the planning survives a restart of Home Assistant."""

    # Keep the storage handle; nothing is read until async_load.
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, PLAN_STORAGE_KEY)
        self._plans: dict[str, list[PlanWindow]] = {}
        self._planning: dict[str, bool] = {}

    # Read the saved plans. A record that cannot be read is skipped with a warning.
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        records = stored.get("plans") if isinstance(stored, dict) else None
        for cp_id, windows in records.items() if isinstance(records, dict) else []:
            try:
                self._plans[cp_id] = [
                    PlanWindow(int(w[0]), int(w[1]), int(w[2]), bool(w[3]) if len(w) > 3 else True) for w in windows
                ]
            except KeyError, TypeError, ValueError, IndexError:
                _LOGGER.warning("Skipping an unreadable plan in storage")
        switches = stored.get("planning") if isinstance(stored, dict) else None
        self._planning = {cp: bool(on) for cp, on in switches.items()} if isinstance(switches, dict) else {}

    # The plan of a charger, or None when the hub has none yet.
    def get(self, cp_id: str) -> list[PlanWindow] | None:
        return list(self._plans[cp_id]) if cp_id in self._plans else None

    # Whether the plan applies to the charger: the app's switch for the planning. On until the app says otherwise.
    def planning_on(self, cp_id: str) -> bool:
        return self._planning.get(cp_id, True)

    # Keep the switch of the planning and schedule a save.
    def set_planning(self, cp_id: str, on: bool) -> None:
        self._planning[cp_id] = on
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # Keep the plan of a charger and schedule a save.
    def set(self, cp_id: str, windows: list[PlanWindow]) -> None:
        self._plans[cp_id] = list(windows)
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # Save now; used when the entry unloads.
    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # The plans as the JSON that is written.
    def _data(self) -> dict[str, Any]:
        return {
            "plans": {
                cp: [[w.weekday, w.start_s, w.end_s, w.enabled] for w in windows] for cp, windows in self._plans.items()
            },
            "planning": dict(self._planning),
        }


MIRROR_STORAGE_KEY = f"{DOMAIN}.mirror"


class MirrorStore:
    """What the vendor mirror keeps across a restart: the open vendor transactions and the charges the vendor missed.

    Without the transactions a charge that runs while Home Assistant restarts cannot be stopped at the vendor, and
    stays open there. A missed charge is one whose StopTransaction the vendor did not take; it can be sent again.
    """

    # Keep the storage handle; nothing is read until async_load.
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, MIRROR_STORAGE_KEY)
        self._transactions: dict[str, dict[int, int]] = {}
        self._missed: dict[str, set[int]] = {}
        # Charges sent again and not answered yet, so a second press does not send them twice. Not saved: after a
        # restart the queue they were in is gone too.
        self._replaying: dict[str, set[int]] = {}
        # Frames still owed to the vendor when Home Assistant stopped, as stored JSON; the mirror reads them back.
        self._queues: dict[str, list[dict[str, Any]]] = {}

    # Read what was saved. A charger whose record cannot be read starts empty, with a warning.
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        stored = stored if isinstance(stored, dict) else {}
        transactions = stored.get("transactions")
        for cp_id, pairs in transactions.items() if isinstance(transactions, dict) else []:
            try:
                self._transactions[cp_id] = {int(hub): int(vendor) for hub, vendor in pairs.items()}
            except TypeError, ValueError, AttributeError:
                _LOGGER.warning("Skipping unreadable vendor transactions in storage")
        queues = stored.get("queues")
        for cp_id, frames in queues.items() if isinstance(queues, dict) else []:
            if isinstance(frames, list):
                self._queues[cp_id] = [frame for frame in frames if isinstance(frame, dict)]
            else:
                _LOGGER.warning("Skipping an unreadable saved mirror queue in storage")
        missed = stored.get("missed")
        for cp_id, ids in missed.items() if isinstance(missed, dict) else []:
            try:
                self._missed[cp_id] = {int(transaction_id) for transaction_id in ids}
            except TypeError, ValueError:
                _LOGGER.warning("Skipping an unreadable list of missed charges in storage")

    # The saved pairs of one charger.
    def transactions(self, cp_id: str) -> dict[int, int]:
        return dict(self._transactions.get(cp_id, {}))

    # Keep the pairs of one charger and schedule a save.
    def save_transactions(self, cp_id: str, pairs: dict[int, int]) -> None:
        self._transactions[cp_id] = dict(pairs)
        self._schedule_save()

    # Remember a charge the vendor did not take, or forget it once the vendor took it.
    def stop_outcome(self, cp_id: str, transaction_id: int, taken: bool) -> None:
        self._replaying.get(cp_id, set()).discard(transaction_id)
        missed = self._missed.setdefault(cp_id, set())
        if taken:
            missed.discard(transaction_id)
        else:
            _LOGGER.warning(
                "The vendor backend did not get the end of charge %s of %s; the resync button can send it",
                transaction_id,
                cp_id,
            )
            missed.add(transaction_id)
        self._schedule_save()

    # Forget missed charges that are not in the history, which the resync cannot send; logs how many.
    def drop_unknown_missed(self, cp_id: str, known: set[int]) -> None:
        missed = self._missed.get(cp_id, set())
        unknown = missed - known
        if unknown:
            _LOGGER.warning("Forgetting %s missed charge(s) of %s that are not in the history", len(unknown), cp_id)
            missed -= unknown
            self._schedule_save()

    # The transaction ids of the charges of one charger that the vendor missed.
    def missed(self, cp_id: str) -> set[int]:
        return set(self._missed.get(cp_id, set()))

    # Mark charges as being sent again; they are left out of the next resync until the vendor answered their stop.
    def mark_replaying(self, cp_id: str, transaction_ids: set[int]) -> None:
        self._replaying.setdefault(cp_id, set()).update(transaction_ids)

    # The charges of one charger that are being sent again right now.
    def replaying(self, cp_id: str) -> set[int]:
        return set(self._replaying.get(cp_id, set()))

    # The frames of one charger still owed to the vendor at the last stop.
    def queue(self, cp_id: str) -> list[dict[str, Any]]:
        return list(self._queues.get(cp_id, []))

    # Keep the frames of one charger still owed to the vendor and schedule a save; an empty list clears them.
    def save_queue(self, cp_id: str, frames: list[dict[str, Any]]) -> None:
        if frames:
            self._queues[cp_id] = list(frames)
        else:
            self._queues.pop(cp_id, None)
        self._schedule_save()

    # Save now; used when the entry unloads.
    async def async_flush(self) -> None:
        await self._store.async_save(self._data())

    # Save a little later, so a burst of changes becomes one write.
    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    # The memory as the JSON that is written. JSON keys are strings, so the hub ids are written as text.
    def _data(self) -> dict[str, Any]:
        return {
            "transactions": {
                cp_id: {str(hub): vendor for hub, vendor in pairs.items()}
                for cp_id, pairs in self._transactions.items()
            },
            "missed": {cp_id: sorted(ids) for cp_id, ids in self._missed.items() if ids},
            "queues": dict(self._queues),
        }
