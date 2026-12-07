"""The mirror's memory in Home Assistant's storage: vendor transaction ids and missed charges survive a restart."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.ocpp_hub.session_store import MirrorStore


# Intent: pairs and missed charges written by one store are read back, as integers, by a new store.
# Why: the pairs are what lets a charge that runs through a restart still end at the vendor.
async def test_mirror_memory_survives_a_restart(hass: HomeAssistant) -> None:
    before = MirrorStore(hass)
    await before.async_load()
    before.save_transactions("TEST0001", {1001: 7001})
    before.stop_outcome("TEST0001", 1000, False)
    await before.async_flush()

    after = MirrorStore(hass)
    await after.async_load()

    assert after.transactions("TEST0001") == {1001: 7001}
    assert after.missed("TEST0001") == {1000}


# Intent: a missed charge is forgotten once the vendor took it, and one that is not in the history is dropped.
# Why: the button must not keep offering charges it already sent or can never send.
async def test_missed_charges_are_forgotten_when_taken_or_unknown(hass: HomeAssistant) -> None:
    store = MirrorStore(hass)
    await store.async_load()
    store.stop_outcome("TEST0001", 1, False)
    store.stop_outcome("TEST0001", 2, False)
    store.stop_outcome("TEST0001", 3, False)

    store.stop_outcome("TEST0001", 1, True)
    store.drop_unknown_missed("TEST0001", {1, 2})

    assert store.missed("TEST0001") == {2}


# Intent: a saved mirror queue is read back by a new store, and an empty list clears it.
# Why: the frames owed to the vendor at a restart must come back once and not be sent again on the next restart.
async def test_mirror_queue_survives_a_restart_and_clears(hass: HomeAssistant) -> None:
    frame = {
        "action": "StopTransaction",
        "payload": {"transactionId": 1001, "meterStop": 5},
        "hub_transaction_id": None,
    }
    before = MirrorStore(hass)
    await before.async_load()
    before.save_queue("TEST0001", [frame])
    await before.async_flush()

    after = MirrorStore(hass)
    await after.async_load()
    restored = after.queue("TEST0001")
    after.save_queue("TEST0001", [])

    assert restored == [frame] and after.queue("TEST0001") == []
