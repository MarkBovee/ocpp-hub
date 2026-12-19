# Changelog

## 0.3.1

Not yet seen on the real charger.

- Fix: a charger that is late with a websocket pong is no longer closed with a closing handshake. The Raedian NEO stays away for minutes or longer after any proper close, and the library's own keepalive closed that way (1011) after 20 seconds. The hub now pings itself, waits 60 seconds and drops the connection without a close frame, which the charger recovers from quickly.
- Every ended charger connection is logged with its close code and reason, so a disconnect can be explained.
- Fix: a charge that runs while Home Assistant restarts now ends at the vendor too. The pairs of hub and vendor
  transaction ids were kept in memory only, so after a restart the mirror did not send the `StopTransaction`, and the
  vendor never closed or processed the charge. The pairs are now stored in `ocpp_hub.mirror`.
- New button `button.ocpp_hub_<id>_resync_vendor` sends the charges the vendor missed to it again, each as a start and
  a stop built from the hub's history. The new action `ocpp_hub.resync_sessions` does the same and, with `since`, also
  sends every charge that ended from that moment on, for charges missed before this version.
- Fix: frames still owed to the vendor when Home Assistant stops (for example while the vendor is unreachable) are
  stored in `ocpp_hub.mirror` and sent first after the restart, so a restart no longer loses a whole charge. A start
  among them keeps the hub's transaction id, so its stop still reaches the vendor under the vendor's id.
- A resync skips a charge whose own stop still waits for the vendor, also sends a finished charge that still holds a
  vendor transaction (its stop was lost), needs the charger to be connected, and forgets missed charges that are not in
  the history.
- Fix: single-phase chargers that report `Energy.Active.Import.Register` with `phase` `L1` (as reported for the Zeeda
  wallbox in issue 34) now show their cumulative and current-session energy. A total register still has priority, and
  two or more phase registers are not added up or guessed as a total. A valid, non-regressive `meterStop` also advances
  the energy register when a charge stops. Tested with a fake charger, not yet seen on a real charger.

## 0.3.0

Energy that Home Assistant can trust, and charges that survive a restart.

Seen on the real charger (Raedian NEO 22T, firmware 2.0.5_134) with this build: it connects and boots, the vendor mirror connects, and the energy sensor showed 147.445 kWh and did not jump at the next quarter. A full charge with this build has not been seen yet. The charge limit code did not change, so setting and clearing a limit was not tested again.

If your energy statistics already grew by hundreds of kWh per hour, the code change does not repair them. Fix the affected hours in Developer tools → Statistics, or use the websocket command `recorder/adjust_sum_statistics`.

- Fix: the energy sensor (`sensor.ocpp_hub_<id>_energy`) is the charger's absolute register and never goes back. The Raedian NEO sends its periodic samples during a charge counted from the start of the charge (with `meterStart` 0) and the real register only at every quarter, so the sensor jumped by the whole register four times an hour and Home Assistant's long-term statistics grew by hundreds of kWh per hour. A reading below the register at the start of the running charge is now read as energy since that start, and a reading that would still make the register go back is left out and logged at debug level with its context.
- Fix: the current-session sensor is the register minus the register at the start of the charge, so it starts at 0 instead of showing the whole register for the first seconds.
- A charge that starts before any register is known (a first connection, or after Home Assistant was down) takes its start register from the first clock-aligned reading; until then its readings do not touch the energy sensor. A relative reading above the start register (a young charger) is still read as relative, and a stop without `meterStop` right after a restart keeps its energy.
- After a restart of Home Assistant with no charge running, the energy sensor shows the stored register at once, so the Energy dashboard does not report it as unavailable. With a charge running it waits for the charger's next reading, because the stored register may be a little behind.
- New action `ocpp_hub.reset_energy_register` forgets the register the hub keeps, for after a meter was replaced or reset. Nothing is written to the charger.
- Fix: a charge that is running while Home Assistant restarts is kept in storage (`ocpp_hub.charges`), so its StopTransaction after the restart still reaches the history and `_last_session`. Before, the stop was ignored and the charge was lost.

## 0.2.1

First public release. The same as 0.2.0, whose release job did not run.

- Fix: the release gate uses the newest run of each required check.

## 0.2.0

First public release.

- Brand images (icon and logo) in `custom_components/ocpp_hub/brand/`, shown by Home Assistant 2026.3 and newer; a README for a public audience; issue templates and private security reporting.

- A calendar entity per charger (`calendar.ocpp_hub_<id>_charging_plan`) shows the charging plan as repeating events, so it can be seen in the calendar dashboard and used in automations. It is read-only; the plan is still changed in the app or with `ocpp_hub.set_plan`.

- The planning switch of the Raedian app (command `b3`) is followed: with the planning off the hub clears its profile so the charger charges freely, with it on the plan is written again. The plan itself is kept either way, and `_app_plan` shows `planning` on or off as an attribute. Which value is on and which off was inferred from four switches.

- Fix: a window the app has switched off is kept in the plan and answered back to the app (it was dropped, so a new line added while the app's planning was off came back empty); only switched-on windows reach the charger.

- `tools/raedian_frames.py` lists the Raedian protocol frames in a Home Assistant log and marks the commands the hub does not decode; `docs/raedian-protocol.md` documents the frame, the commands seen so far (clock sync, device information and others, mostly undecoded) and how to add one.

- Fix: a window the app switches off (instead of removing it) is left out of the plan, so taking a day out of the plan in the app works.

- Fix: the app's planning question is answered before the limit on waiting vendor commands (the app opens with a burst of commands and the planning question was turned away with the rest); the limit is 16 instead of 4.

- Fix: the weekday byte of the app's planning is a day mask (Monday 1, Tuesday 2, Wednesday 4 ...), not a day number. The plan the hub answers now shows on the right days in the app, and a window for several days is read as one window per day.

- One charging plan kept by the hub, shared with the Raedian app: the app's planning is answered from it and what the app writes is taken over by it, `ocpp_hub.set_plan` sets it from Home Assistant, and it is written to the charger as a recurring profile (limit inside and outside the windows from the options). Needs commands passed on. Experimental: what the charger's own firmware planning does is not known.

- The planning of the Raedian app is decoded from its DataTransfer messages and shown as `_app_plan` (the windows per weekday). The protocol layout and its check byte are documented in `core/raedian.py`.

- When commands are passed on, the vendor's own `DataTransfer` channel is passed on too (the Raedian app uses it for its planning screen); the request and the charger's answer are logged in full. Reset, firmware and diagnostics stay refused.

- Schedule helper: choose a Home Assistant schedule helper in the options; the button *Apply schedule* turns its blocks (inside/outside limits, optionally a limit per block) into one recurring daily or weekly profile, under your ceiling. Nothing is written until the button is pressed. The vendor is answered with the charger's real schedule when it asks for more than the present moment.

- Schedule: the charger's schedule for the next 24 hours is shown as an attribute of `_limit_in_effect`, and the service `ocpp_hub.set_schedule` installs a daily recurring schedule of limits (under your ceiling; under 6 A pauses).

- Limits: the limit Home Assistant set and the one the vendor's app set (when commands are passed on) are saved and shown again after a restart, `_limit_in_effect` shows the limit that applies (asked from the charger with `GetCompositeSchedule`), and the vendor is answered with it when it asks for the composite schedule.

- New entities from the status the charger already reports: `plugged_in`, `car_charging`, `problem` and the diagnostic `error_code`.
- Raw OCPP frames are written to the log when the logger `custom_components.ocpp_hub.frames` is set to debug (off by default).

- Session information lives with the session: one `_current_session` sensor (energy so far, with start, duration, tag, peak and average power, highest current per phase, offered current and the hub's limit as attributes) replaces the three loose session sensors, and every stored charge now carries the same numbers.
- Power and phase currents read 0 instead of unknown while the socket delivers nothing, and a reading that carries only the energy register no longer erases the rest.

- Option *Commands from the backend*: pass the vendor's commands on to the charger (off by default). Reset, firmware and diagnostics stay refused; a profile above your current ceiling and configuration keys that could cut the hub off are refused too. Logged with `[forward]`.
- A button *Clear charge limit* removes the hub's profile from the charger.

- Control: `number` charge limit (0 to a ceiling you set, default 16 A; under 6 A pauses) and `switch` to start and stop a charge. The ceiling is an option; every write is logged with `[write]`.

- Charge sessions: the running charge is shown live (`_session_energy`, `_session_started`, `_session_duration`), every finished charge is kept without limit in Home Assistant's storage, `_last_session` lists the newest ones, and the service `ocpp_hub.get_sessions` returns the whole history. A ready dashboard is in `docs/dashboard.md`.

## 0.1.0

- Scaffold release: repository tooling, CI (checks, hassfest, HACS validation), a release gate that waits for green checks on the tagged commit, and an integration shell with a config flow for the port.
- The engine in `core/` starts with the OCPP-J frame helpers; it imports nothing from Home Assistant.
- There is no OCPP server yet. Setting the integration up only stores the port.
