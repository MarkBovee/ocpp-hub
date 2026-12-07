"""Frames to send a finished charge to the vendor backend again, built from the hub's own record of it.

A charge whose StopTransaction never reached the vendor (its transaction id was lost, for example by a restart of
Home Assistant during the charge) stays open at the vendor and is not processed there. Replaying it means a new
StartTransaction with the charge's own start, followed by its StopTransaction under the id the vendor then hands out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .control import HUB_ID_TAG
from .model import ChargeSession


@dataclass(frozen=True, slots=True)
class ReplayFrames:
    """The two requests that tell the vendor about one finished charge. The stop carries the hub's transaction id."""

    hub_transaction_id: int
    start: dict[str, Any]
    stop: dict[str, Any]


# OCPP timestamps in UTC with a Z, the form chargers send.
def _ocpp_time(moment: datetime) -> str:
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat().replace("+00:00", "Z")


# Build the StartTransaction and StopTransaction of a finished charge.
# The meter values are the charger's own when they make sense together. The Raedian NEO counts its stop reading from
# the start of the charge while the hub records the absolute register as the start, so a stop reading below the start
# is replaced by the start plus the charge's energy; the vendor then sees the right amount either way.
def replay_frames(session: ChargeSession) -> ReplayFrames:
    meter_start = round(session.meter_start_wh or 0)
    energy = round(session.energy_wh or 0)
    stop_reading = session.meter_stop_wh
    meter_stop = (
        round(stop_reading) if stop_reading is not None and stop_reading >= meter_start else meter_start + energy
    )
    # OCPP requires an id tag; a record without one gets the tag of a charge the hub started itself.
    id_tag = session.id_tag or HUB_ID_TAG
    start = {
        "connectorId": session.connector_id,
        "idTag": id_tag,
        "meterStart": meter_start,
        "timestamp": _ocpp_time(session.started_at),
    }
    stop: dict[str, Any] = {
        "transactionId": session.transaction_id,
        "idTag": id_tag,
        "meterStop": meter_stop,
        "timestamp": _ocpp_time(session.ended_at),
    }
    if session.stop_reason:
        stop["reason"] = session.stop_reason
    return ReplayFrames(session.transaction_id, start, stop)
