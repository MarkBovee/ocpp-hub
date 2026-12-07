"""Two-way mapping between the transaction ids of the hub and those of the vendor backend."""

from __future__ import annotations

from collections.abc import Callable, Mapping


class TransactionIdMap:
    """The hub is the central system for the charger and hands out ids; the vendor backend hands out its own.

    The mirror shows the vendor a charger whose transactions carry the vendor's ids, so every frame that names a
    transaction is translated on its way to the vendor, and every command from the vendor on its way back.
    """

    # Start with the pairs saved before a restart, or none. `on_change` gets every new state of the map, so the owner
    # can save it: a charge that runs while Home Assistant restarts must still stop under the vendor's id afterwards.
    def __init__(
        self, pairs: Mapping[int, int] | None = None, on_change: Callable[[dict[int, int]], None] | None = None
    ) -> None:
        self._hub_to_vendor: dict[int, int] = dict(pairs or {})
        self._vendor_to_hub: dict[int, int] = {vendor: hub for hub, vendor in self._hub_to_vendor.items()}
        self._on_change = on_change

    # Remember that a hub transaction is the vendor's transaction.
    # Later frames of the same session must carry the id the vendor knows.
    def register(self, hub_id: int, vendor_id: int) -> None:
        self._hub_to_vendor[hub_id] = vendor_id
        self._vendor_to_hub[vendor_id] = hub_id
        self._changed()

    # Translate a hub id for the vendor, or None when the vendor never confirmed that transaction.
    # None lets the caller decide to drop or flag the frame instead of sending an id the vendor cannot match.
    def to_vendor(self, hub_id: int) -> int | None:
        return self._hub_to_vendor.get(hub_id)

    # Translate a vendor id for the hub, or None when it is not ours.
    # A command naming an unknown transaction must be refused rather than applied to another session.
    def to_hub(self, vendor_id: int) -> int | None:
        return self._vendor_to_hub.get(vendor_id)

    # Forget a finished transaction.
    # The map would otherwise grow for as long as Home Assistant runs.
    def forget(self, hub_id: int) -> None:
        vendor_id = self._hub_to_vendor.pop(hub_id, None)
        if vendor_id is not None:
            self._vendor_to_hub.pop(vendor_id, None)
            self._changed()

    # A copy of the pairs, hub id to vendor id, for storage.
    def pairs(self) -> dict[int, int]:
        return dict(self._hub_to_vendor)

    # Tell the owner the map changed.
    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change(self.pairs())

    # Report how many transactions are mapped.
    # Diagnostics and tests need to see that finished sessions are released.
    def __len__(self) -> int:
        return len(self._hub_to_vendor)
