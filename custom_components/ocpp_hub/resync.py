"""Sending finished charges to the vendor backend again: the charges it missed, or every charge since a moment."""

from __future__ import annotations

from datetime import datetime

from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .core.mirror import MirrorUnavailableError
from .runtime import HubRuntime


# Queue the charges of one charger that the vendor missed, and with `since` also every charge that ended from then on.
# A finished charge that still holds a vendor transaction lost its stop (for example from the queue at a restart), so
# it counts as missed too. Charges already being sent again are skipped. Returns how many were queued; the owner gets
# an error when the mirror is off, the charger has no vendor link, or there is nothing to send.
def resync_charges(runtime: HubRuntime, cp_id: str, since: datetime | None = None) -> int:
    mirror = runtime.mirror
    if mirror is None:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="resync_mirror_off")
    store = runtime.mirror_store
    history = list(reversed(runtime.sessions.newest_first(cp_id)))
    store.drop_unknown_missed(cp_id, {session.transaction_id for session in history})
    missed = store.missed(cp_id) | set(store.transactions(cp_id))
    busy = store.replaying(cp_id)
    chosen = [
        session
        for session in history
        if session.transaction_id not in busy
        and (session.transaction_id in missed or (since is not None and session.ended_at >= since))
    ]
    if not chosen:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="resync_nothing")
    try:
        queued = mirror.resync(cp_id, chosen)
    except MirrorUnavailableError as error:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="resync_not_connected") from error
    store.mark_replaying(cp_id, set(queued))
    return len(queued)
