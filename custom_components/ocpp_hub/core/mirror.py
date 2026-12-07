"""The vendor mirror: a read-only copy of what the chargers say, sent on to the vendor's own backend.

The mirror listens to the sessions of the central system. For every connected charger it keeps a link to the vendor
backend where the charger shows up as a virtual charge point. The vendor can look but not touch: its commands are
answered by the mirror and never reach the charger.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any, Protocol

from .control import ControlPolicy
from .frames import Frame
from .mirror_link import MirrorLink
from .mirror_model import MirrorSettings, MirrorStatus
from .mirror_queue import Outgoing
from .mirror_replay import replay_frames
from .model import ChargerSnapshot, ChargeSession
from .plan_bridge import PlanHandler
from .session import SENDER_CHARGER, SENDER_HUB, ChargerSession
from .txid_map import TransactionIdMap

_LOGGER = logging.getLogger(__name__)


class MirrorMemory(Protocol):
    """What the mirror keeps across a restart of Home Assistant, kept by its owner."""

    # The saved pairs of hub and vendor transaction ids of one charger.
    def transactions(self, cp_id: str) -> dict[int, int]: ...

    # Save the pairs of one charger after they changed.
    def save_transactions(self, cp_id: str, pairs: dict[int, int]) -> None: ...

    # Record whether the vendor took the StopTransaction of a charge; one it did not take can be replayed later.
    def stop_outcome(self, cp_id: str, transaction_id: int, taken: bool) -> None: ...

    # The frames of one charger that were still owed to the vendor when Home Assistant stopped.
    def queue(self, cp_id: str) -> list[dict[str, Any]]: ...

    # Save the frames of one charger still owed to the vendor; an empty list clears them.
    def save_queue(self, cp_id: str, frames: list[dict[str, Any]]) -> None: ...


class MirrorUnavailableError(Exception):
    """A charge cannot be sent again because the charger has no link to the vendor backend right now."""


class VendorMirror:
    """A SessionListener that copies the traffic of every charger to the vendor backend."""

    # Keep the settings; no link exists before start() and the first charger.
    # An SSL context can be passed in, for example one Home Assistant already built.
    def __init__(
        self,
        settings: MirrorSettings,
        ssl_context: ssl.SSLContext | None = None,
        clock: Callable[[], datetime] | None = None,
        policy: ControlPolicy | None = None,
        plan_handler: PlanHandler | None = None,
        memory: MirrorMemory | None = None,
    ) -> None:
        self._settings = settings
        self._memory = memory
        self._ssl_context = ssl_context
        self._clock = clock
        self._policy = policy or ControlPolicy()
        self._plan_handler = plan_handler
        self._started = False
        self._links: dict[str, MirrorLink] = {}
        # Kept per charger for as long as the mirror runs: a running session must still be stopped under the vendor's
        # id after the charger reconnected to the hub and its link was rebuilt.
        self._transactions: dict[str, TransactionIdMap] = {}

    # Get ready to accept chargers.
    # Building the default SSL context reads the system certificates from disk, which must not happen on the event
    # loop, so it is done here in a thread, once, before any link needs it.
    async def start(self) -> None:
        if self._settings.use_tls and self._ssl_context is None:
            self._ssl_context = await asyncio.to_thread(ssl.create_default_context)
        self._started = True
        _LOGGER.info("Vendor mirror ready (commands from the vendor backend are refused)")

    # Close every link to the vendor backend and save what each still owed the vendor, so a restart of Home Assistant
    # does not lose it. The links are stopped first, so nothing changes in their queues while they are read.
    async def stop(self) -> None:
        self._started = False
        links = list(self._links.values())
        self._links.clear()
        await asyncio.gather(*(link.stop() for link in links))
        self._save_queues(links)

    # Save what every link still owes the vendor, without stopping anything. Home Assistant does not unload its
    # entries when it shuts down, so this runs at its stop event too; a frame delivered after this moment may then be
    # sent twice, which is better than not at all.
    def save_queues(self) -> None:
        self._save_queues(list(self._links.values()))

    # Hand the pending frames of each link to the memory.
    def _save_queues(self, links: list[MirrorLink]) -> None:
        if self._memory is None:
            return
        for link in links:
            frames = [item.to_dict() for item in link.pending()]
            self._memory.save_queue(link.cp_id, frames)
            if frames:
                _LOGGER.info("Saved %s frame(s) of %s still owed to the vendor backend", len(frames), link.cp_id)

    # The link status of one charger, or None when it has no link right now.
    def status(self, cp_id: str) -> MirrorStatus | None:
        link = self._links.get(cp_id)
        return link.status() if link is not None else None

    # The link status of every charger that has a link.
    def statuses(self) -> dict[str, MirrorStatus]:
        return {cp_id: link.status() for cp_id, link in self._links.items()}

    # A charger connected: follow it with its existing link when one is still delivering, otherwise start a new one.
    def on_connected(self, session: ChargerSession) -> None:
        if not self._started:
            _LOGGER.error("Charger %s connected before the mirror was started; it is not mirrored", session.cp_id)
            return
        existing = self._links.get(session.cp_id)
        if existing is not None and existing.attach(session):
            return
        transactions = self._transactions.get(session.cp_id)
        if transactions is None:
            transactions = self._transactions[session.cp_id] = self._restored_transactions(session.cp_id)
        link = MirrorLink(
            session,
            self._settings,
            transactions,
            self._ssl_context,
            self._link_finished,
            self._clock,
            self._policy,
            self._plan_handler,
            self._stop_listener(session.cp_id),
        )
        self._links[session.cp_id] = link
        link.restore(self._restored_queue(session.cp_id))
        link.start()

    # The frames saved for a charger at the last stop, read once: they are cleared as soon as a link holds them.
    # A frame that cannot be read is skipped with a warning, so one damaged entry does not cost the rest.
    def _restored_queue(self, cp_id: str) -> list[Outgoing]:
        memory = self._memory
        if memory is None:
            return []
        records = memory.queue(cp_id)
        if not records:
            return []
        memory.save_queue(cp_id, [])
        restored: list[Outgoing] = []
        for record in records:
            try:
                restored.append(Outgoing.from_dict(record, ""))
            except KeyError, TypeError, ValueError:
                _LOGGER.warning("Skipping an unreadable saved frame of %s", cp_id)
        if restored:
            _LOGGER.info("Restored %s frame(s) of %s still owed to the vendor backend", len(restored), cp_id)
        return restored

    # The transaction map of a charger as it was saved, wired to save itself again on every change.
    def _restored_transactions(self, cp_id: str) -> TransactionIdMap:
        memory = self._memory
        if memory is None:
            return TransactionIdMap()
        pairs = memory.transactions(cp_id)
        if pairs:
            _LOGGER.info("Restored %s open vendor transaction(s) of %s", len(pairs), cp_id)
        return TransactionIdMap(pairs, lambda changed: memory.save_transactions(cp_id, changed))

    # The callback that hands the outcome of every StopTransaction of one charger to the memory.
    def _stop_listener(self, cp_id: str) -> Callable[[int, bool], None] | None:
        memory = self._memory
        if memory is None:
            return None
        return lambda transaction_id, taken: memory.stop_outcome(cp_id, transaction_id, taken)

    # Send finished charges of one charger to the vendor again, each as a start and a stop. Returns the transaction
    # ids that were queued; a charge whose own stop still waits is skipped. The charger must be connected, because the
    # vendor only talks to a charge point that is there.
    def resync(self, cp_id: str, sessions: Iterable[ChargeSession]) -> list[int]:
        link = self._links.get(cp_id)
        if link is None or not link.session.snapshot.connected:
            raise MirrorUnavailableError(f"charger {cp_id} has no link to the vendor backend")
        queued: list[int] = []
        for session in sessions:
            frames = replay_frames(session)
            if not link.replay(frames):
                _LOGGER.info(
                    "Charge %s of %s still has its stop waiting; not sent again", session.transaction_id, cp_id
                )
                continue
            _LOGGER.info(
                "Sending charge %s of %s to the vendor again: %s to %s, meter %s to %s Wh",
                frames.hub_transaction_id,
                cp_id,
                frames.start["timestamp"],
                frames.stop["timestamp"],
                frames.start["meterStart"],
                frames.stop["meterStop"],
            )
            queued.append(frames.hub_transaction_id)
        return queued

    # The mirror reads frames, not snapshots: the link remembers what it needs from the frames themselves.
    def on_snapshot(self, snapshot: ChargerSnapshot) -> None:
        return None

    # Pass a frame to the link of its charger: the charger's requests go to the vendor, the hub's answers help to pair
    # transaction ids.
    def on_frame(self, cp_id: str, sender: str, frame: Frame) -> None:
        link = self._links.get(cp_id)
        if link is None:
            return
        if sender == SENDER_CHARGER:
            link.charger_frame(frame)
        elif sender == SENDER_HUB:
            link.hub_frame(frame)

    # Finished charges are the entities' business; the mirror forwards frames, which already carry them.
    def on_session_finished(self, session: ChargeSession) -> None:
        return None

    # A charger session ended. When a newer session of the same charger already took over, the end of the old one is
    # not a reason to stop anything; the old session's disconnect can arrive after the new one connected.
    def on_disconnected(self, cp_id: str) -> None:
        link = self._links.get(cp_id)
        if link is not None and not link.session.snapshot.connected:
            link.charger_gone()

    # Forget a link that has ended, unless a newer link already took its place.
    def _link_finished(self, link: MirrorLink) -> None:
        if self._links.get(link.cp_id) is link:
            del self._links[link.cp_id]
