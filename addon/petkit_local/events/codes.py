"""The PetKit protocol knowledge base: every event code, topic and enum we know.

This module is DATA, not behaviour. `events/normalize.py` normalizes transports,
`events/decode.py` renders values for humans, and both read their meaning from
here. Keeping it separate is what lets the panel's Debug view show *why* a
label says what it says: the confidence grade and the firmware provenance are
fields, not comments.

Nine namespaces, deliberately never merged
------------------------------------------
NS1 `HTTP_EVENT_CODES`  -- numeric `event_type` on `POST /dev_event_report`.
NS2 `CLOUD_RECORD_TYPES`-- the PetKit *cloud*'s `LitterRecord.subContent[]
                           .eventType`. QUARANTINED: it overlaps NS1 on 5/8/10
                           with DIFFERENT meanings. Recorded so the collision
                           is documented; never consulted when labelling a
                           device report.
NS3 `MQTT_EVENT_TOPICS` -- `/sys/{pk}/{dn}/thing/event/{name}/post` suffixes.
NS4 `RECORD_TYPES`      -- media classification strings in cloud records.
NS5 `WORK_MODES` etc.   -- `state.workState.workMode`, the CURRENT operation.
NS6 `FEED_SRC` etc.     -- feeder dispensing sub-fields.
NS7 `ERROR_FLAGS`       -- the named bits inside a state report's `err{}`
                           object. Per device family, like NS1.
NS8 `BLE_OPCODES`       -- the `cmd` of a frame relayed to or from a BLE
                           fountain. Not an event code at all; listed here
                           because what we send an accessory is protocol too.
NS9 `BLE_RECORD_EVENTS` -- the `event_type` WE give a row built from an
                           accessory's own history records (a CTW3's drinks) or
                           from a warning in its status.
                           Never on any wire: neither carries a code, so
                           the name is ours, and `ble_` keeps it clear of NS3.

Where the two evidence sources disagree
---------------------------------------
Two independent sources feed this table, and they are authoritative for
different things:

  * A **firmware RE pass** over the T5's `/app/bin/{cloud,ctrl}` binaries is
    authoritative for a code's MEANING and NAME. Its `a0`/`v0` values are
    internal dispatch ids, NOT wire codes -- note that a0=4 is shared by four
    different operations -- so a mismatch in content SHAPE does not undermine
    the naming.
  * A **wire capture** (268 events, real T5 id=10000001 firmware 943,
    2026-07-22..27) is authoritative for content SHAPE on this firmware.

Every `EventCode.grade` records which of those two backs the row, and
`EventCode.note` records the disagreement verbatim when there is one. Nothing
here is inferred from a reference project alone; `grade="unverified"` marks a
row we have never seen on the wire.

The corpus that grades these rows
---------------------------------
Episode composition across all 268 captured events, which is what pins the
mechanism codes to the operation they belong to::

    23 x ('3','8')                          action=2  -> deodorizing cycle
    21 x ('17','3','5')                     action=0  -> cleaning cycle
    23 x ('17',)                                      -> solo cycle step
    23 x ('10','9')                                   -> the visit itself
    31 x ('20',)   31 x ('24',)                       -> appeared + result
     8 x ('1','2')                                    -> error raised/cleared
     1 x ('13','17','3','4','5')            action=0
     1 x ('13','14','15','16','3','4','7')  action=9  -> maintenance session

`action` therefore carries NS5's work mode: the action=0 episode terminates in
code 5 (cleaning done), the action=9 episode in code 7 (reset done), and
action=2 occurs exactly 23 times against 23 toilet visits. Code 8 co-occurs
with action=2 in 23 of 23 episodes and never with any other mode, which is why
it is "Deodorizing" and not "Cleaning started".
"""
from __future__ import annotations

from dataclasses import dataclass, field

from petkit_local.utils.coerce import to_float, to_int
from petkit_local.utils.const import (
    DEVICE_TYPES_ALL, DEVICE_TYPES_FEEDER, DEVICE_TYPES_LITTER,
    DEVICE_TYPES_PURIFIER, DEVICE_TYPES_WATER_FOUNTAIN,
)

# --- device families -------------------------------------------------------
# Codenames come from utils/const.py so this table and ha/categories.py
# can never disagree about which models exist.

ANY_DEVICE = frozenset(DEVICE_TYPES_ALL)
LITTER = frozenset(DEVICE_TYPES_LITTER)
FEEDER = frozenset(DEVICE_TYPES_FEEDER)
FOUNTAIN = frozenset(DEVICE_TYPES_WATER_FOUNTAIN)
PURIFIER = frozenset(DEVICE_TYPES_PURIFIER)

#: Ingenic-based litter boxes. The older T3/T4 report only the handful of
#: completion codes the cloud API also exposes; everything mechanism-level is
#: new with the T5 generation.
LITTER_NEXT_GEN = frozenset({"t5", "t6", "t7"})

#: Embedded-Linux fountains — today just the W7H (EverSweet Ultra AI).
#:
#: Sharing the `fountain` category with the Bluetooth EverSweets says almost
#: nothing about shared protocol. The W7H has two tanks, a tray, a lift valve,
#: two pumps, a heater, ten hall switches, a camera and an NPU; a W5 has a pump
#: and a filter. Every table below that came out of the W7H's own `ctrl` is
#: therefore keyed on THIS set and not on the category, because a W4 or W5 that
#: ever sent a colliding name would otherwise be answered in a vocabulary
#: describing hardware it does not have — which is the same failure as the
#: HTTP `event_type` codes being per-category rather than global, one level
#: further down.
FOUNTAIN_NEXT_GEN = frozenset({"w7h"})

#: Models carrying the N60 liquid deodorizer. PetKit sells the N60 for the
#: Purobot Max Pro and Max Pro 2, the Purobot Ultra and the Purobot Crystal Duo
#: — `t5`, `t6` and `t7` here, plus the plain "Max Pro" which maps to no
#: codename in this repo (see `utils/const.py`). This read `{"t5"}` and claimed
#: the T6/T7 do not have it, which is wrong and came from no source; it silently
#: withheld the deodorizer event codes from two thirds of the models that have
#: the hardware. Deliberately NOT written as `LITTER_NEXT_GEN` even though the
#: two sets coincide today: "has an N60" and "is the newer generation" are
#: different claims and only one of them is about a consumable.
#:
#: NOT having an N60 does not mean not spraying. A model without the built-in
#: unit can take an optional K3 (Pura Air) over BLE, which provides the same
#: deodorizing function — consistent with `k3LightSwitch` appearing in a real
#: T4 property post, the T4 having no N60. So do not narrow anything
#: spray-shaped to this set on the assumption that the rest cannot spray; this
#: set is about the built-in consumable only. A K3's own consumables arrive as
#: `battery`/`liquid` LEVELS on its parent's report (`bridge._update_linked_k3`),
#: not as the reset date the N60 countdown uses, so the two are not
#: interchangeable sources even where the function is the same.
#:
#: The N60 countdown and the Reset N60 button ARE about the built-in unit, so
#: those two are narrowed to this set (`ha/categories.py`,
#: `devices/consumables.py`). A T3/T4 has no `sprayDays` to be told and no
#: evidenced meaning for `start_action: 10`; the cartridge of a K3 linked to it
#: is read where it is measured, the K3's own `k3_liquid`.
LITTER_N60 = frozenset({"t5", "t6", "t7"})
#: Litter boxes with no N50 cartridge: the Purobot Ultra, whose own app uses
#: the code pypetkitapi calls RESET_N50_DEODOR for Pack (see
#: `ha/entities/buttons.py::LITTER_T6_BUTTONS`). The T7 is not listed although
#: the reference integration offers it no N50 reset either: nothing here has
#: seen a T7, and a guess would take a sensor away from somebody's box.
LITTER_WITHOUT_N50 = frozenset({"t6"})
#: T6 introduced the wander/melt/package cycles.
LITTER_T6_PLUS = frozenset({"t6", "t7"})
#: Feeders with a camera; the eat/move/pet detection topics are theirs alone.
FEEDER_CAMERA = frozenset({"d4h", "d4sh"})
#: Litter boxes seen relaying a BLE accessory over HTTP, i.e. sending the
#: `dev_event_report` twins (51/52/53) of the `ble_relay_*` MQTT topics: the
#: T5 generation, and a T4 on firmware 1.652 relaying a CTW3 (2026-11). The
#: T4 is the ESP32 model; reading the Ingenic generation's set as the whole
#: list is what left its 52 classified by nothing.
LITTER_BLE_RELAY = LITTER_NEXT_GEN | frozenset({"t4"})
#: Feeders seen relaying a BLE accessory over HTTP: a D4SH relaying a CTW3
#: (proxied, 2026-11) sent 51, 52 and 53 dozens of times a day. Kept to what
#: was seen, like the litter set above -- the D4H has the same `relay_*` pack
#: functions in its `ctrl`, but no D4H has been seen relaying.
FEEDER_BLE_RELAY = frozenset({"d4sh"})

# --- grades ----------------------------------------------------------------

#: Firmware RE and the wire capture agree, or one of them is decisive alone.
CONFIRMED = "confirmed"
#: Derived from content shape and episode composition; no firmware name.
INFERRED = "inferred"
#: Named by firmware RE but never observed on our wire. Rendered normally,
#: badged in the Debug view so an unproven payload shape is visible.
UNVERIFIED = "unverified"
#: The two sources disagree and the disagreement is not resolved. `note` says
#: how. The label follows the firmware (meaning); the shape follows capture.
CONFLICTED = "conflicted"

GRADES = frozenset({CONFIRMED, INFERRED, UNVERIFIED, CONFLICTED})

# --- event_kind buckets ----------------------------------------------------
# The values `classify_event_kind` may return. `web/panel.py` filters and
# `ha/publisher.py` fan-out both switch on these, so the set is a contract.

KIND_TOILET = "toilet_visit"
KIND_CLEANING = "cleaning"
KIND_PET = "pet"
KIND_MOTION = "motion"
KIND_ERROR = "error"
KIND_FEEDING = "feeding"
KIND_DRINKING = "drinking"
KIND_SYSTEM = "system"
KIND_OTHER = "other"

EVENT_KINDS = frozenset({
    KIND_TOILET, KIND_CLEANING, KIND_PET, KIND_MOTION, KIND_ERROR,
    KIND_FEEDING, KIND_DRINKING, KIND_SYSTEM, KIND_OTHER,
})

# --- roles -----------------------------------------------------------------
# What a code does within its episode. `group_sessions` uses `anchor`/`role`
# to decide which event heads a Timeline card.

ROLE_VISIT_SUMMARY = "visit_summary"
ROLE_START = "start"
ROLE_DONE = "done"
ROLE_STEP = "step"
ROLE_STOP = "stop"
ROLE_ERROR_START = "error_start"
ROLE_ERROR_OVER = "error_over"
ROLE_DETECTION = "detection"

#: `done_word` of the W7H's deep-clean (disinfect) completion. Read by
#: `normalize.apply_derived_state` and `decode.event_label`, which must not
#: treat it as a litter clean or read its `result` from the litter table.
DEEP_CLEAN_DONE_WORD = "deep cleaning"

#: The episodes, other than a toilet visit, whose Timeline card carries a
#: duration: the `done_word` of the report that closes them. A pet drinking
#: at a fountain and a pet eating at a camera feeder are spans of a pet's
#: behaviour, the same as a visit; a feed is the motor's, and is not timed.
#:
#: `events/sessions.py::_episode_duration` reads them, from the closing
#: report's own span when it has one, else from the start report of the same
#: episode (the start that `opens` this word), else from the closing report's
#: own start against its arrival -- and never from anything else. How far
#: each source is evidenced is in the rows: the fountain's pair is captured on
#: both transports, the feeder's eating codes are `inferred`.
TIMED_DONE_WORDS = frozenset({"drinking", "eating"})


@dataclass(frozen=True)
class EventCode:
    """One event type, in either the HTTP (NS1) or MQTT (NS3) namespace.

One row per code, carrying everything known about it — which is what
    makes completeness testable. Split across parallel membership sets instead,
    a code that belongs to none of them classifies as "other" and renders as
    "Event 13", and finding it means cross-checking every set by hand.

    Attributes:
        kind: The `event_kind` bucket, from `EVENT_KINDS`.
        label: Static human label, used when `content` decodes to nothing.
        grade: Evidence grade, from `GRADES`.
        detail: Collapse behind the Timeline's "show N more steps" expander.
        anchor: May head a Timeline card of its own.
        role: Position within its episode; see the `ROLE_*` constants.
        done_word: Noun for the rich completion label ("cleaning" ->
            "Auto cleaning completed"). Only meaningful when `role` is
            `ROLE_DONE`.
        mode_from: `content` key holding an NS5 work mode that qualifies the
            label, e.g. `action` -> "Odor removal - mechanism started".
        firmware: RE function name and dispatch id, verbatim, or "".
        families: Device codenames that emit this code.
        note: Caveat or source disagreement, rendered in the Debug view.
    """

    kind: str
    label: str
    grade: str = CONFIRMED
    detail: bool = False
    anchor: bool = False
    role: str = ""
    done_word: str = ""
    mode_from: str = ""
    firmware: str = ""
    families: frozenset[str] = field(default=ANY_DEVICE)
    note: str = ""
    #: For an event whose CONTENT cannot say which way it went. Holds
    #: `(state key, label when present, label when absent)`: the device state
    #: attached to the report is consulted instead. Code 17 is the case this
    #: exists for -- the switch-on and the switch-off are byte-identical
    #: payloads and only `state.lightState` tells them apart.
    state_label: tuple[str, str, str] | None = None
    #: For a `ROLE_START` code: the `done_word` of the completion that closes
    #: its episode. It is what pairs a start with its end when a card is timed
    #: (`TIMED_DONE_WORDS`); a start naming nothing is paired with nothing. It
    #: has to be said per code because kind and role do not separate them: a
    #: camera feeder's `feed_start` and `eat_start` are both a feeding start.
    opens: str = ""


# --- NS1: HTTP dev_event_report numeric codes ------------------------------
# Keys are strings because the wire sends `event_type=10` inside a form body
# and `from_event_report` never coerces it -- the stored column is TEXT.
#
# THE CODES ARE PER DEVICE CATEGORY, NOT GLOBAL. This is the single most
# dangerous property of the namespace: code 2 is `err_over` on a litter box and
# `feed_over` on a D4H feeder (firmware RE of both binaries). A flat
# code -> meaning table would confidently label a feeder's completed meal as a
# cleared fault. Hence one table per category and a `lookup` that takes the
# device codename.

LITTER_HTTP_CODES: dict[str, EventCode] = {
    "1": EventCode(
        kind=KIND_ERROR, label="Error", anchor=True, role=ROLE_ERROR_START,
        firmware="err_start_event_report (a0=1)", families=LITTER_NEXT_GEN,
        note="Observed 8 times, always paired with a code 2 sharing its "
             "event_id. Content {err, msg, detail}; msg and detail were "
             "empty in every capture, so the cause comes from err alone.",
    ),
    "2": EventCode(
        kind=KIND_ERROR, label="Error cleared", role=ROLE_ERROR_OVER,
        firmware="err_over_event_report (a0=2)", families=LITTER_NEXT_GEN,
        note="Its start_time equals the episode id suffix, i.e. it points "
             "back at when the fault began.",
    ),
    "3": EventCode(
        kind=KIND_CLEANING, label="Mechanism started", detail=True,
        role=ROLE_START, mode_from="action",
        firmware="pk_event_pack_work_start", families=LITTER_NEXT_GEN,
        note="Opens a work cycle of whatever mode `action` names -- cleaning, "
             "odor removal or maintenance. It is NOT cleaning-specific: a flat "
             "'Cleaning (mechanism)' label misreads every other mode.",
    ),
    "4": EventCode(
        kind=KIND_CLEANING, label="Mechanism step", grade=CONFLICTED,
        detail=True, role=ROLE_STEP, mode_from="action",
        firmware="dump/reset/smooth/spray_over_event_report (a0=4)",
        families=LITTER_NEXT_GEN,
        note="A SHARED completion code, dispatched by an internal v0 sub-type: "
             "0x86 dump (dump_weight), 0x8d reset and 0x99 smooth "
             "(litter_weight), 0xaa/0xad spray (key), and on the T6 also 248 "
             "melt (content is only {start_time}) and 256 package "
             "({start_time, sn, secret, type, start_reason, result, err}). "
             "CONFLICT: both T5 captures carry none of those shapes but the "
             "stop-family {pos, reason, action, err}, so the sub-type set is "
             "incomplete. Labelled from `action` until a capture settles it.",
    ),
    "5": EventCode(
        kind=KIND_CLEANING, label="Cleaning done", role=ROLE_DONE,
        done_word="cleaning", firmware="pk_event_pack_clean_over",
        families=LITTER,
        note="Co-occurs with action=0 in all 22 captures. Carries the waste "
             "report (img, aesKey, clean_weight, litter_percent, box, "
             "ph_reason) that the RE's shorter shape omits.",
    ),
    "6": EventCode(
        kind=KIND_CLEANING, label="Litter emptied", grade=UNVERIFIED,
        role=ROLE_DONE, done_word="litter empty", families=LITTER,
        note="Never seen on our wire. Shape {start_time, over_time, "
             "start_reason, pos, current, result, err, components, "
             "dump_weight} per the reference.",
    ),
    "7": EventCode(
        kind=KIND_CLEANING, label="Reset done", role=ROLE_DONE,
        done_word="reset", families=LITTER,
        note="Seen once, terminating the action=9 maintenance session, and "
             "its shape matched the documented one exactly -- which is what "
             "upgraded this row from a low-confidence cross-namespace guess.",
    ),
    "8": EventCode(
        kind=KIND_CLEANING, label="Deodorizing", role=ROLE_DONE,
        done_word="deodorizing",
        firmware="pk_event_pack_spray_and_liquid_reset_over", families=LITTER,
        note="Co-occurs with action=2 (odor removal) in 23 of 23 episodes and "
             "never with any other mode, which rules out the tempting "
             "'Cleaning started' reading. The RE's `key` field is absent from "
             "all 23 captures.",
    ),
    "9": EventCode(
        kind=KIND_TOILET, label="Weight check", detail=True, role=ROLE_STEP,
        firmware="pk_event_pack_pet_in", families=LITTER_NEXT_GEN,
        note="Mid-visit sample; shares the visit's event_id with code 10.",
    ),
    "10": EventCode(
        kind=KIND_TOILET, label="Toilet visit", anchor=True,
        role=ROLE_VISIT_SUMMARY, firmware="pk_event_pack_pet_out",
        families=LITTER,
        note="The authoritative visit record: time_in/time_out, is_shit, "
             "shit_weight, pet_weight, count, area, score_info, img.",
    ),
    "11": EventCode(
        kind=KIND_CLEANING, label="Litter correction done", grade=UNVERIFIED,
        role=ROLE_DONE, done_word="litter correction",
        firmware="correct_over_event_report (a0=0xb)",
        families=LITTER_NEXT_GEN,
    ),
    "12": EventCode(
        kind=KIND_CLEANING, label="Levelling done", grade=INFERRED,
        role=ROLE_DONE, done_word="levelling", families=frozenset({"t4"}),
        note="One T4 capture (fw 1.652, 2026-10-22): 24 s after a remote "
             "start_action 4, closing the code 3 that opened with action=4. "
             "Content {start_time, over_time, start_reason, pos, current, "
             "result, components, litter_weight, err}, the completion shape "
             "of code 5 without the waste fields. One observation, hence "
             "inferred.",
    ),
    "13": EventCode(
        kind=KIND_CLEANING, label="Mechanism step", grade=INFERRED,
        detail=True, role=ROLE_STEP, mode_from="action",
        families=LITTER_NEXT_GEN,
        note="Emitted by T5 firmware 943 (2 captures) although the RE lists "
             "12/13/19/22/23 as absent. Shape {pos, reason, action} puts it "
             "in the stop family beside 14/15/16; no firmware name exists, so "
             "none is invented.",
    ),
    "14": EventCode(
        kind=KIND_CLEANING, label="Motor stop requested", detail=True,
        role=ROLE_STOP, mode_from="action",
        firmware="stop_start_event_report (a0=0xe)", families=LITTER_NEXT_GEN,
    ),
    "15": EventCode(
        kind=KIND_CLEANING, label="Motor stop paused", detail=True,
        role=ROLE_STOP, mode_from="action",
        firmware="stop_suspend_event_report (a0=0xf)",
        families=LITTER_NEXT_GEN,
    ),
    "16": EventCode(
        kind=KIND_CLEANING, label="Motor stop resumed", detail=True,
        role=ROLE_STOP, mode_from="action",
        firmware="stop_continue_event_detect (a0=0x10)",
        families=LITTER_NEXT_GEN,
    ),
    "17": EventCode(
        kind=KIND_CLEANING, label="Light cycle", detail=True,
        role=ROLE_DONE, done_word="light cycle",
        state_label=("lightState", "light on", "light off"),
        firmware="light_over_event_report (a0=0x11)",
        families=LITTER_NEXT_GEN,
        note="The LED illuminator, literally. `ctrl` drives white and IR LEDs "
             "over PWM (pk_pwm_ctrl_whiteLight_*, pk_pwm_mode_force_irLight_*), "
             "raises this with an open reason (pk_set_event_light_open_reason, "
             "'set light on reason = %d'), tracks it beside cleaning "
             "(clean_light_sta with auto_clear_sta and lightAssist) and closes "
             "it on pk_toilet_over_judge_light_off. LBCommand.LIGHT is action "
             "7, matching NS5 workMode 7.\n\n"
             "It fires TWICE per use -- once as the light comes on and once as "
             "it goes off -- and the two payloads are IDENTICAL apart from "
             "start_time. What separates them is the attached device state: "
             "`lightState` is present with workProcess=1 while the light is "
             "on, and absent once it is off. Across 47 captures, 45 of 46 "
             "consecutive reports alternate on/off, giving 23 clean pairs, "
             "with a 115s automatic cycle. The manual pair recorded from the "
             "panel ran 14s because it was switched off by hand.\n\n"
             "The 3.8s median of `ts - start_time` is REPORT LATENCY, not the "
             "cycle length; its closeness to the firmware's 'need wait 3s' is "
             "a coincidence, not a reading of the cycle. "
             "`from_clear` is 1 on 44 of 47 and may be the `light_open_reason` "
             "the RE calls `key`, but it discriminates nothing we can check, "
             "so it stays a guess.",
    ),
    "18": EventCode(
        kind=KIND_CLEANING, label="Litter correction", grade=UNVERIFIED,
        detail=True, role=ROLE_STEP,
        firmware="sand_correct_event_report (a0=0x12)",
        families=LITTER_NEXT_GEN,
    ),
    "19": EventCode(
        kind=KIND_CLEANING, label="Spray triggered", grade=INFERRED,
        detail=True, role=ROLE_STEP, families=frozenset({"t4"}),
        note="T4 (fw 1.652) with a Pura Air linked, 2026-10-22/23: sent "
             "first in every odor-removal cycle, 5 of 5 -- two remote "
             "(reason=2) and three automatic after a visit (reason=0) -- and "
             "a few seconds before the code 3 with action=2. Content "
             "{reason, pos, type, item_id}; type was 1 every time, and "
             "item_id 0 except once, when it held 460621, the id of the "
             "box's own dev_schedule_get entry. Read as the spray being "
             "handed to the Pura Air; never seen without one.",
    ),
    "20": EventCode(
        kind=KIND_PET, label="Appeared", anchor=True,
        firmware="pk_event_pack_pet_and_wander", families=LITTER_NEXT_GEN,
        note="A pet was seen and recorded but never used the box: petEvent=1 "
             "with toiletEvent=0 and no cleaning follows. The app counts it "
             "under 'Pet', NEVER under 'Toileting'. The T6's wander events "
             "(pk_event_pack_wander_event_msg / wander_end) share this code "
             "through a thin wrapper with flag=0, so a wander arrives here "
             "rather than under a code of its own.",
    ),
    "21": EventCode(
        kind=KIND_CLEANING, label="Deodorant reset done", grade=UNVERIFIED,
        role=ROLE_DONE, done_word="deodorant reset",
        firmware="pk_event_pack_liquid_reset_over (v0=0x15)",
        families=LITTER_N60,
        note="N60 liquid deodorizer. Not T5-only: see LITTER_N60.",
    ),
    "24": EventCode(
        kind=KIND_PET, label="Detection result", detail=True,
        role=ROLE_DETECTION,
        firmware="package_pet_discern_event_report (v0=0x18)",
        families=LITTER_NEXT_GEN,
        note="Closes a code 20 episode, linked by content.related_event. Its "
             "score_info is usually EMPTY -- 31 of 33 captures -- while code 10 "
             "carries an id/score pair in 25 of 27, so the pet identity "
             "normally arrives on the visit summary rather than here. Not "
             "never, though: 2 of the 33 did carry one, and both were the "
             "largest detections in the set. Content is {related_event, count, "
             "area, score_info}, and the device emits it as INVALID JSON (the "
             "related_event value is an unquoted bare token) -- see "
             "ingest._repair_bare_values.",
    ),
    # 51/52/53 are BLE relay TRANSPORT (KIND_SYSTEM): stored by neither
    # transport, never a Timeline row -- see `is_transport`.
    "51": EventCode(
        kind=KIND_SYSTEM, label="BLE relay started", detail=True,
        families=LITTER_BLE_RELAY,
        note="Confirmed on a T5 (fw 943, HTTP capture). Content "
             "{start_time, start_reason, action, device: {mac, type}}. "
             "The MQTT equivalent is ble_relay_start/post. Also sent by a "
             "T4 (fw 1.652) on HTTP while relaying a CTW3: 4 reports in 7 "
             "days (2026-11); none of the T4's payloads is captured here, "
             "so the content shape is the T5's.",
    ),
    "52": EventCode(
        kind=KIND_SYSTEM, label="BLE relay finished", grade=INFERRED,
        detail=True, families=LITTER_BLE_RELAY,
        note="Read as the HTTP twin of ble_relay_over/post. Seen only from a "
             "T4 (fw 1.652) on HTTP relaying a CTW3: 11 reports in 7 days "
             "(2026-11), beside 4 of code 51 and 15 of code 53, and no "
             "payload of it is captured here. The reading rests on two "
             "things, neither a firmware name: it sits between relay start "
             "(51) and relay data (53), the order the same T4 posts "
             "ble_relay_start, ble_relay_over and ble_response in over MQTT "
             "(tests/fixtures/t4_ble_relay_and_data_get.json); and it "
             "outnumbers 51, as ble_relay_over outnumbers ble_relay_start -- "
             "the parent reports one when the link comes up (action 1), "
             "another when it closes (action 0) and one for a failed connect "
             "(result 6). Listed for the T5 generation because that firmware "
             "sends 51 and 53 over HTTP; a T5 sending 52 has not been seen.",
    ),
    "53": EventCode(
        kind=KIND_SYSTEM, label="BLE relay data", detail=True,
        families=LITTER_BLE_RELAY,
        note="Confirmed on a T5 (fw 943, HTTP capture). Content "
             "{payload: [{cmd, data}], device: {type, mac}}. "
             "The MQTT equivalent is ble_response/post. Also sent by a T4 "
             "(fw 1.652) on HTTP while relaying a CTW3: 15 reports in 7 days "
             "(2026-11), content not captured here. Over HTTP nothing decodes "
             "the frames it carries: the accessory's readings are read only "
             "from ble_response, i.e. only while the parent is on MQTT.",
    ),
}

#: Model-specific HTTP event meaning, confirmed on two stock T4/1.652 boxes.
#: Other models keep the generic, unverified event-18 interpretation above.
T4_LITTER_CALIBRATION_EVENT = "18"
T4_LITTER_CALIBRATION_DONE = EventCode(
    kind=KIND_CLEANING, label="Litter level calibrated", grade=CONFIRMED,
    role=ROLE_DONE, done_word="litter calibration", families=frozenset({"t4"}),
    note="Observed after the official app's Finish operation: result=1, "
         "litter.percent=100 and litter.usedTimes=0. The completion snapshot "
         "can retain work_mode=6 after the operation has finished.",
)
T4_LITTER_CALIBRATION_RESULTS = {1: "completed"}


#: Codes absent from both the firmware RE and our wire. Left unmapped on
#: purpose so `classify_event_kind` logs them once if a T6/T7 ever sends one,
#: rather than silently bucketing them into a family they may not belong to.
#: 12 and 19 left this set when a T4 sent them (see their rows).
UNKNOWN_HTTP_CODES = frozenset({"22", "23"})


#: Feeder HTTP codes. Code 2 came from the D4H firmware RE; codes 3 and 4
#: were confirmed on a live D4SH (fw 248, HTTP). The D4H's `ctrl` has no
#: `*_event_report` wrappers except `pk_event_report` itself, so further codes
#: are set inside a `pk_event_pack_*` body behind a dispatch that the
#: disassembly does not resolve to a constant.
#:
#: Known pack functions without a recovered code: err_start, err_over.
#: (eat_start, eat_over, pet_event and pet_discern are tied to 5, 6, 8 and 24
#: by what their owners saw on the wire, not by the binary -- hence `inferred`
#: on all four rows below. relay_start, relay_over and relay_response are tied
#: to 51, 52 and 53 the same way: a D4SH relaying a CTW3 sends those numbers,
#: the litter box's numbers for the same three reports -- again the wire, not
#: the binary, so those three rows are `inferred` too.)
FEEDER_HTTP_CODES: dict[str, EventCode] = {
    "2": EventCode(
        kind=KIND_FEEDING, label="Feeding done", anchor=True, role=ROLE_DONE,
        done_word="feeding", firmware="pk_event_pack_feed_over_event_msg (a0=2)",
        families=FEEDER,
        note="The collision that proves these codes are per-category: 2 is "
             "`feed_over` here and `err_over` on a litter box. Content is "
             "{id, day, manual, time, online_state, eat_video, state}.",
    ),
    "3": EventCode(
        kind=KIND_FEEDING, label="Feeding started", detail=True,
        role=ROLE_START, families=FEEDER,
        note="Confirmed on a live D4SH (fw 248, HTTP). Content "
             "{id, day, manual, time, online_state} matches MQTT "
             "feed_start/post from the same model (fw 867). "
             "state.feeding is 1 or 2 while the motor runs.",
    ),
    "4": EventCode(
        kind=KIND_FEEDING, label="Feeding done", anchor=True,
        role=ROLE_DONE, done_word="feeding", families=FEEDER,
        note="Confirmed on a live D4SH (fw 248, HTTP). Content "
             "{mark, start_time, id, day, manual, time, real_amount1, "
             "real_amount2, completed_at, result, err_code, media} "
             "matches MQTT feed_over/post. Coexists with code 2 "
             "(same kind, simpler shape, from the D4H firmware RE); "
             "which code a given model sends is not yet settled.",
    ),
    "5": EventCode(
        kind=KIND_FEEDING, label="Eating started", detail=True,
        role=ROLE_START, grade=INFERRED, families=FEEDER_CAMERA,
        opens="eating",
        note="Snapshot event on a live D4SH (fw 248, HTTP), content "
             "{img, aesKey, mark, start_time} — same shape as codes 7 and 8. "
             "Read as `eat_start` by the device's OWNER from the attached "
             "recordings (proxy was off, so not from the app's own labels): "
             "the clip shows eating beginning. Seen once, ~9 s before a "
             "feed_over (code 4) at 18:21. The matching firmware pack function "
             "is pk_event_pack_eat_start_event_msg, but its HTTP event_type "
             "is not literal in the binary, so the number-to-name link is the "
             "owner's, not the RE's. NOTE codes are PER CATEGORY: 5 is "
             "`drink_start` on a fountain and something else again on a litter "
             "box. Times the eating card code 6 heads (`opens`): the span "
             "from this report's arrival to 6's, both of them inferred.",
    ),
    "6": EventCode(
        kind=KIND_FEEDING, label="Eating done", anchor=True,
        role=ROLE_DONE, done_word="eating", grade=INFERRED,
        firmware="pk_event_pack_eat_over_event_msg",
        families=FEEDER_CAMERA,
        note="Reported from a live D4SH (fw 895, HTTP, 2026-10-12) by the "
             "owner of another fork; NO capture of it is in this repository, "
             "so the grade is the most that report supports. As described: "
             "its content.related_event is the id of the code 5 "
             "(`eat_start`) that opened the episode, it arrives when the cat "
             "leaves the bowl, and it carries the eating preview image. The "
             "same pair (5 starts, 6 ends) is the fountain's "
             "drink_start/drink_over, which IS captured. The firmware pack "
             "function exists, but its HTTP event_type is not literal in the "
             "binary. `done_word` is 'eating', so `is_feed_done` does not "
             "date Last Feed from it. Its card's duration is the span back to "
             "the code 5 of the same event_id, or of the one its "
             "content.related_event names; without a 5, its own "
             "start_time/mark against its arrival (5 carries both, 6's "
             "content is not captured); with neither, none.",
    ),
    "7": EventCode(
        kind=KIND_MOTION, label="Motion detected", anchor=True,
        families=FEEDER_CAMERA,
        note="Confirmed on a live D4SH (fw 248, HTTP). Content "
             "{img, aesKey, mark, start_time} — a snapshot event, "
             "same shape as litter code 20 without the detection flags. "
             "Six occurrences in quick succession (55-190s apart) point to "
             "motion detection rather than pet identification. "
             "The firmware has both pk_event_pack_move_event_msg and "
             "pk_event_pack_pet_event_msg; which one produces this code "
             "is not resolved.",
    ),
    "8": EventCode(
        kind=KIND_PET, label="Pet detected", anchor=True, grade=INFERRED,
        families=FEEDER_CAMERA,
        note="Snapshot event on a live D4SH (fw 248, HTTP), content "
             "{img, aesKey, mark, start_time} — same shape as codes 5 and 7. "
             "Read as `pet` (pet appeared) by the device's OWNER from the "
             "attached recordings (proxy was off, not the app's labels): the "
             "clip shows the cat. Seen both around feeds (18:21) and standing "
             "alone well after them (18:29, 21:06), which fits pet appearance "
             "rather than the feed sequence. Firmware sibling is "
             "pk_event_pack_pet_event_msg; the HTTP event_type is not literal "
             "in the binary, so the number-to-name link is the owner's, not "
             "the RE's. Code 8 is `err_over`-adjacent on other categories — "
             "these numbers are per-category.",
    ),
    "24": EventCode(
        kind=KIND_PET, label="Detection result", detail=True,
        role=ROLE_DETECTION, grade=INFERRED,
        firmware="pk_event_pack_pet_discern_msg (0x18)",
        families=FEEDER_CAMERA,
        note="Reported from a live D4SH (fw 895, HTTP, 2026-10-12) by the "
             "owner of another fork; NO capture of it is in this repository. "
             "As described it is the feeder's face-recognition verdict, "
             "content {related_event, count, area, pet_id, tracker_info, "
             "vomit_info} -- the shape of the fountain's code 24, which IS "
             "captured, and the same number as the litter box's. That three "
             "category tables agree on 24 is a property of this code, not a "
             "licence to share rows. The firmware name and its 0x18 are that "
             "fork's reading and were not re-derived here.",
    ),
    # 51/52/53 are BLE relay TRANSPORT (KIND_SYSTEM), as on a litter box:
    # stored by neither transport, never a Timeline row -- see `is_transport`.
    # Rows of their own rather than the litter ones shared: the litter rows'
    # content shapes are a T5's capture, and nothing here is captured.
    "51": EventCode(
        kind=KIND_SYSTEM, label="BLE relay started", grade=INFERRED,
        detail=True, families=FEEDER_BLE_RELAY,
        note="Seen on a live D4SH (HTTP, proxied, 2026-11) while it relayed a "
             "CTW3 fountain, dozens of times a day beside 52 and 53; no "
             "payload of it is captured here, so its content shape is not "
             "known on a feeder. Read as the feeder's relay_start (a pack "
             "function its `ctrl` has, whose event_type is not literal in "
             "the binary) because 51 is the litter box's "
             "relay start (confirmed on a T5) and the MQTT twin is "
             "ble_relay_start/post. Inferred, not confirmed: the numbers "
             "are per category and only the wire ties this one to the name.",
    ),
    "52": EventCode(
        kind=KIND_SYSTEM, label="BLE relay finished", grade=INFERRED,
        detail=True, families=FEEDER_BLE_RELAY,
        note="Seen on a live D4SH (HTTP, proxied, 2026-11) relaying a CTW3, "
             "dozens of times a day; no payload of it is captured here. Read "
             "as the feeder's relay_over, the HTTP twin of "
             "ble_relay_over/post: it sits between relay start (51) and "
             "relay data (53) in the observed stream, the order a parent "
             "posts ble_relay_start, ble_relay_over and ble_response in over "
             "MQTT, and it is the litter box's 52 (itself inferred, from a "
             "T4). Neither a firmware name nor a capture backs it.",
    ),
    "53": EventCode(
        kind=KIND_SYSTEM, label="BLE relay data", grade=INFERRED,
        detail=True, families=FEEDER_BLE_RELAY,
        note="Seen on a live D4SH (HTTP, proxied, 2026-11) relaying a CTW3, "
             "dozens of times a day beside 51 and 52; content not captured "
             "on a feeder. Read as the feeder's relay_response, the HTTP twin "
             "of ble_response/post, because 53 is the litter box's relay "
             "data (confirmed on a T5, {payload: [{cmd, data}], device}). "
             "Over HTTP nothing decodes the frames it carries.",
    ),
}

#: Fountain HTTP codes. Sparse until more families have HTTP captures: the W7H
#: is the only embedded-Linux fountain, and a Bluetooth EverSweet has no HTTP
#: path at all, so the codes are keyed on `FOUNTAIN_NEXT_GEN`.
FOUNTAIN_HTTP_CODES: dict[str, EventCode] = {
    # 1, 2 and 3 share their NUMBERS with litter 1/2/3 and, as far as the shape
    # goes, their meanings — but this is a separate per-category table, and a
    # fountain row is evidence only for the fountain. All three arrived on a W7H
    # (capture 2026-11, fw 456, the official app in proxy mode) in the same
    # session as code 12, before the device was up on MQTT.
    "1": EventCode(
        kind=KIND_ERROR, label="Error", grade=INFERRED, anchor=True,
        role=ROLE_ERROR_START, families=FOUNTAIN_NEXT_GEN,
        note="Seen on a W7H (capture 2026-11, fw 456) around a failed deep "
             "clean. Read as an error start from its pairing with code 2 and "
             "the litter table's code 1; no firmware name and its content "
             "was not captured.",
    ),
    "2": EventCode(
        kind=KIND_ERROR, label="Error cleared", role=ROLE_ERROR_OVER,
        families=FOUNTAIN_NEXT_GEN,
        note="W7H (capture 2026-11, fw 456): arrived ~10 s after the app's "
             "thing.service.reset_cycle_pump, carrying err \"cycM\", after "
             "which err{} was empty and pumpState back to 0. Confirmed for "
             "that shape; other faults clearing are assumed to look the same.",
    ),
    "3": EventCode(
        kind=KIND_CLEANING, label="Work started", grade=INFERRED, detail=True,
        role=ROLE_START, mode_from="action", families=FOUNTAIN_NEXT_GEN,
        note="W7H (capture 2026-11, fw 456), before MQTT was up. Taken as the "
             "HTTP twin of MQTT work_start, so `action` decodes against "
             "FOUNTAIN_W7H_WORK_MODES; the content itself was not captured.",
    ),
    "5": EventCode(
        kind=KIND_DRINKING, label="Drinking started", detail=True,
        role=ROLE_START, families=FOUNTAIN_NEXT_GEN, opens="drinking",
        note="Confirmed on a W7H (fw 456, HTTP capture). Content "
             "{event_start} matches MQTT drink_start/post shape.",
    ),
    "6": EventCode(
        kind=KIND_DRINKING, label="Drinking done", anchor=True,
        role=ROLE_DONE, done_word="drinking", families=FOUNTAIN_NEXT_GEN,
        note="Confirmed on a W7H (fw 456, HTTP capture). Content "
             "{img, aesKey, mark, start_time, event_start, event_end, "
             "drink_time, media, upload, drinkDetection, pet_id, "
             "tracker_info, vomit_info} matches MQTT drink_over/post. "
             "The only drinking report carrying a span of its own, so its "
             "card is timed event_end - event_start, both the device's "
             "clock. `drink_time` is not read as one: in the device block "
             "the same name is a timestamp (state_tables.py).",
    ),
    "12": EventCode(
        kind=KIND_CLEANING, label="Deep clean done", anchor=True,
        role=ROLE_DONE, done_word=DEEP_CLEAN_DONE_WORD,
        families=FOUNTAIN_NEXT_GEN,
        note="Confirmed on a W7H (capture 2026-11, fw 456, the official app "
             "in proxy mode): sent over HTTP while the device was not yet on "
             "MQTT, where its twin is disinfect_over/post. Content "
             "{start_time, event_start, event_end, start_reason, result, "
             "err}. `result` is FOUNTAIN_W7H_DISINFECT_RESULTS, NOT the litter "
             "RESULT table, where 2 means something else.",
    ),
    "20": EventCode(
        kind=KIND_PET, label="Appeared", anchor=True,
        families=FOUNTAIN_NEXT_GEN,
        note="Same role as litter code 20 but a DIFFERENT category table. "
             "Confirmed on a W7H (fw 456, HTTP capture). Content "
             "{img, aesKey, mark, start_time, upload, media, petDetection}.",
    ),
    "24": EventCode(
        kind=KIND_PET, label="Detection result", detail=True,
        role=ROLE_DETECTION, families=FOUNTAIN_NEXT_GEN,
        note="Same role as litter code 24. Confirmed on a W7H (fw 456). "
             "Content {related_event, count, area, pet_id, tracker_info, "
             "vomit_info}. Emitted as INVALID JSON (bare related_event "
             "token) -- same quirk as litter code 24.",
    ),
}

#: Category name -> its HTTP code table. Categories with no recovered codes map
#: to an empty table rather than being absent, so `lookup` never has to guess
#: which family a codename belongs to.
HTTP_CODES_BY_CATEGORY: dict[str, dict[str, EventCode]] = {
    "litter": LITTER_HTTP_CODES,
    "feeder": FEEDER_HTTP_CODES,
    "fountain": FOUNTAIN_HTTP_CODES,
    "purifier": {},
}

#: The category assumed when a caller has no device to hand. Litter is the only
#: family we have ever captured on the HTTP path, and it is what every stored
#: event in the reference corpus came from.
DEFAULT_HTTP_CATEGORY = "litter"

_CATEGORY_DEVICE_TYPES: tuple[tuple[str, frozenset[str]], ...] = (
    ("litter", LITTER),
    ("feeder", FEEDER),
    ("fountain", FOUNTAIN),
    ("purifier", PURIFIER),
)


def category_of(device_type: str | None) -> str | None:
    """Behavioural category for a device codename, or None if unrecognised.

    Mirrors `ha/categories.py::spec_for_device` without importing it --
    that module pulls in the whole HA entity tree, and this one must stay a
    leaf so anything can read the protocol tables.
    """
    if not device_type:
        return None
    codename = device_type.lower()
    for name, members in _CATEGORY_DEVICE_TYPES:
        if codename in members:
            return name
    return None


# --- NS2: cloud record eventType (QUARANTINED) -----------------------------
# The PetKit cloud's LitterRecord.subContent[].eventType. Recorded ONLY so the
# collision with NS1 is documented. Nothing reads this when labelling a device
# report, and nothing should: NS2's 8 is deodorization while NS1's 8 is also
# deodorization but NS2's 5/10 do not line up with ours. Merging the two
# namespaces is a documented invariant violation.

CLOUD_RECORD_TYPES: dict[int, str] = {
    5: "Cleaning event",
    6: "Litter empty / dump",
    7: "Reset",
    8: "Deodorization / spray",
    10: "Pet used box",
}


# --- NS3: MQTT thing/event/{name}/post topics ------------------------------

MQTT_EVENT_TOPICS: dict[str, EventCode] = {
    # -- litter: work cycle
    # A real W7H sends this too (live log, 2026-08-01), so the fountain is in
    # `families` — the set says who EMITS a code, and leaving it litter-only
    # while a fountain sends it is the sort of gap that makes a table look
    # complete when it is not.
    #
    # `mode_from="action"` was annotated here as not resolving on a fountain.
    # It resolves: the W7H's `work_start` content is
    # `{"pos","reason","item_id","action"}`, so every fountain job was being
    # named out of the litter enum. The fix is `work_modes_for`, not dropping
    # the qualifier — the action IS the job and is the most useful thing on the
    # card.
    "work_start": EventCode(
        kind=KIND_CLEANING, label="Work started", role=ROLE_START,
        mode_from="action", families=LITTER | FOUNTAIN_NEXT_GEN),
    "work_suspend": EventCode(
        kind=KIND_CLEANING, label="Work paused", detail=True, role=ROLE_STOP,
        families=LITTER),
    "work_continue": EventCode(
        kind=KIND_CLEANING, label="Work resumed", detail=True, role=ROLE_STOP,
        families=LITTER),
    "clean_over": EventCode(
        kind=KIND_CLEANING, label="Cleaning done", role=ROLE_DONE,
        done_word="cleaning", families=LITTER),
    "dump_over": EventCode(
        kind=KIND_CLEANING, label="Dumping done", role=ROLE_DONE,
        done_word="litter empty", families=LITTER),
    "reset_over": EventCode(
        kind=KIND_CLEANING, label="Reset done", role=ROLE_DONE,
        done_word="reset", families=LITTER),
    "smooth_over": EventCode(
        kind=KIND_CLEANING, label="Leveling done", grade=CONFIRMED,
        role=ROLE_DONE, done_word="leveling",
        families=LITTER_NEXT_GEN | {"t4"}),
    "correct_over": EventCode(
        kind=KIND_CLEANING, label="Litter correction done", grade=UNVERIFIED,
        role=ROLE_DONE, done_word="litter correction", families=LITTER_NEXT_GEN),
    "sand_correct_over": EventCode(
        kind=KIND_CLEANING, label="Litter level corrected", grade=UNVERIFIED,
        role=ROLE_DONE, done_word="litter correction", families=LITTER_NEXT_GEN),
    "light_over": EventCode(
        kind=KIND_CLEANING, label="Light cycle done", grade=CONFIRMED,
        detail=True, role=ROLE_DONE, done_word="light cycle",
        state_label=("lightState", "light on", "light off"),
        families=LITTER_NEXT_GEN,
        note="The MQTT twin of code 17, and it behaves the same way: two "
             "reports per use whose payloads are identical apart from "
             "start_time, told apart only by the attached device state. "
             "Confirmed on a live T5 (2026-07-29): the report inside a "
             "cleaning episode carried lightState={workReason:0,"
             "workProcess:1} and the one 114s later carried none -- the "
             "on/off pattern and the ~115s automatic cycle that code 17's "
             "note records. The second report is a SEPARATE episode with its "
             "own event_id and no link back, so it heads its own card."),
    "spray_over": EventCode(
        kind=KIND_CLEANING, label="Deodorizing done", grade=CONFIRMED,
        role=ROLE_DONE, done_word="deodorizing", families=LITTER_N60,
        note="N60 liquid deodorizer. Present on every model that takes an N60 "
             "refill, not the T5 alone -- see LITTER_N60."),
    "liquid_reset_over": EventCode(
        kind=KIND_CLEANING, label="Deodorant reset done", grade=CONFIRMED,
        role=ROLE_DONE, done_word="deodorant reset", families=LITTER_N60,
        firmware="pk_event_pack_liquid_reset_over_event_msg",
        note="Observed end to end on a T5: an N60 reset from PetKit's app "
             "arrives as thing.service.start {\"start_action\":10}, the box "
             "answers work_start (content action:10, reason:2) and then this, "
             "~1s later, content {start_time, over_time, start_reason, pos, "
             "current, result, err, components, litter_weight}. It moves "
             "`sprayResetTime` to the moment of the reset -- the event is named "
             "for the liquid while the field it moves is named for the spray, "
             "so do not read the names as identifying different consumables. "
             "Deliberately NOT in ingest._CLEAN_DONE_WORDS: a consumable reset "
             "is not a clean and must not date Last Clean."),
    "melt_over": EventCode(
        kind=KIND_CLEANING, label="Melt cycle done", grade=CONFIRMED,
        role=ROLE_DONE, done_word="melt cycle", families=LITTER_T6_PLUS),
    "package_over": EventCode(
        kind=KIND_CLEANING, label="Bagging done", grade=CONFIRMED,
        role=ROLE_DONE, done_word="bagging", families=LITTER_T6_PLUS),
    # -- litter: pet
    "pet_in": EventCode(
        kind=KIND_TOILET, label="Pet entered", detail=True, role=ROLE_START,
        families=LITTER),
    "pet_out": EventCode(
        kind=KIND_TOILET, label="Pet left", anchor=True,
        role=ROLE_VISIT_SUMMARY, families=LITTER),
    # No longer unverified: a real W7H sent four of these (2026-07-31), each
    # with `content.related_event` pointing back at its `pet_detect` and the
    # `count`/`area`/`pet_id`/`tracker_info`/`vomit_info` shape this row
    # assumed. The fountain was missing from `families`, so every one of them
    # would have classified as "other" on the model that actually sends them.
    "pet_discern": EventCode(
        kind=KIND_PET, label="Detection result", detail=True,
        role=ROLE_DETECTION, families=LITTER_NEXT_GEN | FOUNTAIN_NEXT_GEN),
    "pet_wander": EventCode(
        kind=KIND_PET, label="Pet nearby", grade=UNVERIFIED, anchor=True,
        families=LITTER_T6_PLUS),
    "wander_over": EventCode(
        kind=KIND_PET, label="Pet left the area", grade=UNVERIFIED,
        detail=True, families=LITTER_T6_PLUS),
    # -- motor stop (litter)
    "stop_start": EventCode(
        kind=KIND_CLEANING, label="Motor stop requested", grade=CONFIRMED,
        detail=True, role=ROLE_STOP, families=LITTER_NEXT_GEN | {"t4"}),
    "stop_suspend": EventCode(
        kind=KIND_CLEANING, label="Motor stop paused", grade=CONFIRMED,
        detail=True, role=ROLE_STOP, families=LITTER_NEXT_GEN),
    "stop_continue": EventCode(
        kind=KIND_CLEANING, label="Motor stop resumed", grade=CONFIRMED,
        detail=True, role=ROLE_STOP, families=LITTER_NEXT_GEN),
    # -- feeder
    "feed_start": EventCode(
        kind=KIND_FEEDING, label="Feeding started", detail=True,
        role=ROLE_START, families=FEEDER),
    "feed_over": EventCode(
        kind=KIND_FEEDING, label="Feeding done", anchor=True, role=ROLE_DONE,
        done_word="feeding", families=FEEDER),
    "feed_stop": EventCode(
        kind=KIND_FEEDING, label="Feeding cancelled", role=ROLE_STOP,
        families=FEEDER),
    "eat_start": EventCode(
        kind=KIND_FEEDING, label="Eating started", detail=True,
        role=ROLE_START, families=FEEDER_CAMERA, opens="eating"),
    "eat_over": EventCode(
        kind=KIND_FEEDING, label="Eating done", anchor=True, role=ROLE_DONE,
        done_word="eating", families=FEEDER_CAMERA,
        note="No content of it is captured here, on either transport. Its "
             "card is timed as feeder code 6's is: back to the eat_start of "
             "the same episode, else its own start_time/mark, else not at "
             "all."),
    # -- fountain
    # CONFIRMED on a real W7H (capture 2026-07-31): two `drink_start` frames,
    # each carrying `content.event_start` and the standard state snapshot. The
    # matching `drink_over` was captured later (see its row).
    "drink_start": EventCode(
        kind=KIND_DRINKING, label="Drinking started", detail=True,
        role=ROLE_START, families=FOUNTAIN_NEXT_GEN, opens="drinking"),
    # CONFIRMED on a real W7H (live log, 2026-08-01), where it arrived one
    # second after a `drink_start`. The meaning is the device's own vocabulary
    # rather than a guess: the reverse-engineered field map names
    # `addWaterState` "add-water (refill) procedure active", alongside the
    # `addWaterSwitch` / `addWaterMode` / `addWaterFrequent` settings this same
    # fountain accepts. Without a row it rendered as "add_water_over (other)".
    #
    # Graded on the SHAPE being seen and the name being sourced. Whether it also
    # reports a result or a volume in `content` is not known — no capture of the
    # payload itself, only of the topic.
    "add_water_over": EventCode(
        kind=KIND_CLEANING, label="Refill done", grade=INFERRED, anchor=True,
        role=ROLE_DONE, done_word="refilling", families=FOUNTAIN_NEXT_GEN),
    "drink_over": EventCode(
        kind=KIND_DRINKING, label="Drinking done", grade=CONFIRMED,
        anchor=True, role=ROLE_DONE, done_word="drinking",
        families=FOUNTAIN_NEXT_GEN,
        note="188 in one W7H capture (2026-08-11), with content "
             "{event_start, img, aesKey, upload, media, mark}. The note that "
             "this had never been seen is gone with them. No event_end, so "
             "its card is timed from the drink_start of the same event_id "
             "(arrival to arrival), else from its own event_start against "
             "its arrival, which adds the report's latency."),
    # The two water-treatment jobs, from the same capture: 3 and 2 frames,
    # content `{img, aesKey, mark, upload, media, event_start, event_end}` --
    # the `add_water_over` shape, which is what they are siblings of.
    "flush_over": EventCode(
        kind=KIND_CLEANING, label="Flush done", anchor=True, role=ROLE_DONE,
        done_word="flushing", families=FOUNTAIN_NEXT_GEN),
    "water_change_over": EventCode(
        kind=KIND_CLEANING, label="Water change done", anchor=True,
        role=ROLE_DONE, done_word="changing the water",
        families=FOUNTAIN_NEXT_GEN),
    "disinfect_over": EventCode(
        kind=KIND_CLEANING, label="Deep clean done", anchor=True,
        role=ROLE_DONE, done_word=DEEP_CLEAN_DONE_WORD,
        families=FOUNTAIN_NEXT_GEN,
        note="Captured on a W7H (2026-11, fw 456) as "
             "thing/event/disinfect_over/post; the MQTT twin of fountain "
             "HTTP code 12, same content. Ends the start_action 4 cycle, "
             "and on success the device then starts a refill by itself "
             "(work_start action 2). `result` is "
             "FOUNTAIN_W7H_DISINFECT_RESULTS, not the litter RESULT table."),
    # -- shared detection
    "move_detect": EventCode(
        kind=KIND_MOTION, label="Motion detected", anchor=True,
        families=FEEDER_CAMERA | LITTER_NEXT_GEN),
    "pet_detect": EventCode(
        kind=KIND_PET, label="Pet detected", anchor=True,
        families=FEEDER_CAMERA | LITTER_NEXT_GEN | FOUNTAIN_NEXT_GEN),
    "cvr_event": EventCode(
        kind=KIND_MOTION, label="Recording event", grade=UNVERIFIED,
        anchor=True, families=LITTER_NEXT_GEN | FEEDER_CAMERA),
    "appeared": EventCode(
        kind=KIND_PET, label="Appeared", grade=UNVERIFIED, anchor=True,
        families=LITTER_NEXT_GEN),
    # -- errors
    "error_start": EventCode(
        kind=KIND_ERROR, label="Error", anchor=True, role=ROLE_ERROR_START),
    "error_over": EventCode(
        kind=KIND_ERROR, label="Error cleared", role=ROLE_ERROR_OVER),
    # -- transport chatter. These are handled by mqtt/bridge.py for their side
    # effects and never persisted as events, but they are listed so a reader
    # of this table sees the complete topic set rather than an edited one.
    "property": EventCode(
        kind=KIND_SYSTEM, label="State update", detail=True),
    "property_post": EventCode(
        kind=KIND_SYSTEM, label="State update", detail=True,
        families=FEEDER_CAMERA),
    "data_get": EventCode(
        kind=KIND_SYSTEM, label="Config requested", detail=True),
    "ble_response": EventCode(
        kind=KIND_SYSTEM, label="BLE response", detail=True),
    "ble_relay_start": EventCode(
        kind=KIND_SYSTEM, label="BLE relay started", grade=CONFIRMED,
        detail=True),
    "ble_relay_over": EventCode(
        kind=KIND_SYSTEM, label="BLE relay finished", grade=CONFIRMED,
        detail=True),
    "connect_start": EventCode(
        kind=KIND_SYSTEM, label="BLE connect started", grade=INFERRED,
        detail=True, families=frozenset({"t4"}),
        note="Seen only from a T4 (fw 1.652) on MQTT, 3 times in 7 days "
             "(2026-11), on a box relaying a CTW3; no payload of it is "
             "captured here and no firmware "
             "name is recovered. Read from its name as the parent opening a "
             "Bluetooth link -- the counterpart of the thing.service.connect "
             "we send, beside ble_relay_start -- which accessory it is for "
             "is not known. Nothing handles it, so it is transport like the "
             "rest of this group and is not stored."),
}

#: THE TRANSPORT RULE, for both transports at once: an event whose code is
#: `KIND_SYSTEM` is plumbing -- state pushes, config requests, the BLE relay's
#: start/finish/data -- and is handled only for its side effects. It is never
#: stored as an event row, so it never reaches the Timeline (panel or app
#: API), its day counts, the phone's notifications or an HA event entity.
#: The kind is the rule, rather than a list, because a list is what drifted:
#: the bridge once skipped three of six topics, and the HTTP twins 51/52/53 of
#: `ble_relay_*` were stored by `dev_event_report` as Timeline rows because
#: nothing on that path asked at all.
#:
#: Who applies it: `mqtt/bridge.py` through `MQTT_TRANSPORT_TOPICS`, the HTTP
#: `dev_event_report` handler through `is_transport` (per device category --
#: a numeric code means something else on a feeder), and
#: `EventStore.query_timeline`, which hides `KIND_SYSTEM` rows stored before
#: this rule reached the HTTP path (`backfill_event_rows` regrades them first).
#: The live log still shows each one as the raw HTTP request or MQTT frame.
MQTT_TRANSPORT_TOPICS = frozenset(
    name for name, code in MQTT_EVENT_TOPICS.items() if code.kind == KIND_SYSTEM)


def mqtt_event_names(kind: str, families: frozenset[str]) -> list[str]:
    """Every MQTT event name of `kind` that a device in `families` emits.

    Order follows the table, which groups related cycles together.
    """
    return [name for name, code in MQTT_EVENT_TOPICS.items()
            if code.kind == kind and code.families & families]


def event_type_names(kind: str, families: frozenset[str]) -> list[str]:
    """Every event_type of `kind` a device in `families` fires, both transports.

    This is what an HA `event` entity's `event_types` list is derived from
    (`ha/entities/events.py`): HA silently drops a fired event_type that the
    discovery config did not declare, so the accepted list has to be these
    tables filtered the same way the firing side (`normalize.entity_for_event`)
    resolves them — a hand-maintained copy is one more parallel collection to
    drift.

    The MQTT names come first, then the numeric HTTP codes of each category
    `families` belongs to, because over HTTP the code itself is what fires:
    a T4 or a D4 never sends an MQTT name, and without its codes here every
    one of its events was dropped. A code is listed whatever its own
    `families`, as long as they meet the entity's: `lookup` resolves an HTTP
    code by category alone, so a T4 that sends a `LITTER_NEXT_GEN` code (it
    does send `3`) still fires it.
    """
    names = mqtt_event_names(kind, families)
    for category, members in _CATEGORY_DEVICE_TYPES:
        if members & families:
            names += [key for key, code in HTTP_CODES_BY_CATEGORY[category].items()
                      if code.kind == kind]
    return names


# --- NS4: RecordType media classification ----------------------------------
# Strings the cloud record API uses to classify recorded media. Distinct from
# our moduleType -> category mapping in events/ingest.py: this namespace comes
# from the app side and is what a future cloud-record importer would speak.

RECORD_TYPES: dict[str, str] = {
    "eat": "Eating",
    "feed": "Feeding",
    "move": "Motion",
    "pet": "Pet",
    "toileting": "Toileting",
    "waste_check": "Waste check",
    "dish_before": "Bowl before",
    "dish_after": "Bowl after",
    "drink_over": "Drinking",
    "pet_detect": "Pet detected",
}


# --- NS5: workMode / workProcess / safeWarn --------------------------------
# state.workState.* -- the CURRENT operation, not a historical event. Also the
# table the HTTP codes' `action` field decodes against (see module docstring).

# T4 work_mode=6 is calibration, confirmed in the state attached to HTTP
# event 18 on two stock T4/1.652 devices. Keep this mode namespace separate
# from the start_action command with the same observed integer.
T4_LITTER_CALIBRATION_MODE = 6

WORK_MODES: dict[int, str] = {
    0: "cleaning",
    1: "dumping",
    2: "odor removal",
    3: "resetting",
    4: "leveling",
    5: "calibrating",
    6: "reset deodorant",
    7: "light cycle",
    8: "reset max deodorant",
    9: "maintenance",
}

#: Only these three have been observed in `action`: 0 (24x), 2 (23x), 9 (6x).
#: The rest of the enum comes from the state-side reference and is rendered
#: but graded lower by `events/decode.py`.
WORK_MODES_OBSERVED = frozenset({0, 2, 9})

#: T4 Android 14.1.0 T4CalibrateLitterTwoFragment.onClick calls
#: controlDevice(id, 6, 1), producing type=start, kv={"start_action":6}.
#: Independently confirmed in the official API's HTTP heartbeat downlink,
#: then on two stock T4/1.652 devices. This is the final confirmation after
#: filling to MAX and double-pressing OK, not startCorrect/start_action=5.
T4_LITTER_CALIBRATION_ACTION = 6

#: What a litter box's `thing.service.start {"start_action": N}` asks it to do,
#: as the APP's own buttons — which is not the same question `WORK_MODES` above
#: answers. That table decodes a mode the box reports; this one records what
#: was seen going the other way.
#:
#: Every entry is a single isolated tap in PetKit's app on a T6, captured and
#: mapped 2026-08-09. Light and Level were each pressed several times to check
#: they were not toggling through a sequence.
#:
#: Read alongside `WORK_MODES`, four values agree outright (0, 1, 3, 4) and one
#: more agrees with pypetkitapi's LBCommand (7 LIGHT). **8 does not.** LBCommand
#: calls it RESET_N50_DEODOR; the tap that produced it was Pack, the
#: waste-packing cycle. The disagreement is not resolvable from here and it is
#: not cosmetic — one reading is a bookkeeping no-op and the other moves the
#: mechanism — so the row is graded `conflicted` and `ha/entities/buttons.py`
#: publishes the code under the name the tap gives it, on that model only.
#:
#: NOT a whitelist, unlike `FOUNTAIN_W7H_START_ACTIONS`: that set is the literal
#: `cmp` chain out of the firmware, so a value outside it is known to be
#: ignored. This is a list of taps somebody made. 2, 9 and 10 are absent here
#: and are all real (deodorize, maintenance, N60 reset — 10 confirmed against
#: the real cloud on a T5), because the T6 action sheet does not offer them.
#: Nothing may validate against this table.
#:
#: 7 is "light" on every model, but WHICH light is per model: a T6's camera
#: illuminator, a T4's linked K3 (`T4_K3_LIGHT_COMMANDS`, which has no
#: illuminator of its own).
LITTER_START_ACTIONS: dict[int, tuple[str, str]] = {
    0: ("scoop", CONFIRMED),
    1: ("empty", CONFIRMED),
    3: ("reset", CONFIRMED),
    4: ("level", CONFIRMED),
    7: ("light", CONFIRMED),
    8: ("pack waste", CONFLICTED),
    11: ("open sealed door", CONFIRMED),
}

#: Where the T4 K3-light rows below come from.
#:
#: A proxy capture of PetKit's app on a Pura Max 2 (T4, firmware 1.652) with a
#: linked Pura Air K3, 2026-11-21, the owner toggling the app's K3 light on and
#: off (issue #133).
T4_K3_LIGHT_CAPTURE = "proxy capture of the official app, T4 fw 1.652 + K3, 2026-11-21"

#: The action code a T4 drives its linked K3's light with.
T4_K3_LIGHT_ACTION = 7

#: A T4's `start_action`/`end_action` 7: the linked K3's LIGHT, on and off.
#:
#: The same integer the T6 uses for its camera illuminator
#: (`LITTER_START_ACTIONS[7]`) and `WORK_MODES[7]` "light cycle"; a T4 has no
#: illuminator, and on it the light is the K3's. From `T4_K3_LIGHT_CAPTURE`:
#:
#:   * ON — the cloud sent `thing.service.start {"start_action":7}`, the T4
#:     answered `thing/event/work_start/post {"action":7,"reason":2}`, and its
#:     `property/post` `device.k3LightSwitch` went 0 -> 1. Command, echo and
#:     state all seen: `confirmed`.
#:   * OFF — the cloud sent `thing.service.end {"end_action":7}` when the owner
#:     switched the light off in the app, and the owner saw it go off. The
#:     `property/post` taking `k3LightSwitch` back to 0 was NOT captured, so
#:     the command is the cloud's own but its effect rests on the owner's eyes:
#:     `inferred`.
#:
#: Not known: whether the K3 switches its light off by itself after
#: `k3Config.singleLightTime` (120) seconds. `k3LightSwitch` is the state to
#: read either way, so nothing here assumes it stays on.
T4_K3_LIGHT_COMMANDS: dict[str, tuple[str, str]] = {
    "start_action": ("K3 light on", CONFIRMED),
    "end_action": ("K3 light off", INFERRED),
}

#: T4 state fields about its linked K3, as the state parsers flatten them.
#:
#: `k3LightSwitch` is nested as `device.k3LightSwitch` in the property post
#: (and in the state report, whose shape is the same), 0/1. Seen going 0 -> 1
#: in `T4_K3_LIGHT_CAPTURE`, and at 0 in earlier T4 property posts
#: (`tests/test_state_parsers.py`). Seen at 1 -> 0 never: see the OFF row
#: above.
#:
#: `k3Id` is top level, beside the K3's `battery`/`liquid` the parent relays
#: (`mqtt/ble_relay.py::update_linked_k3`): the id of the K3 the T4 holds in its
#: one slot. Nonzero in every report from a T4 with a K3; that an unlinked T4
#: reports 0 rather than leaving it out is inferred from the unlink write
#: (`k3Id: 0`, `web/api/ble.py`), not captured.
T4_K3_STATE_FIELDS: dict[str, tuple[str, str]] = {
    "k3LightSwitch": ("K3 light on/off", CONFIRMED),
    "k3Id": ("id of the linked K3, 0 for none", INFERRED),
}

#: The Purobot Ultra's privacy ("home") mode, as `property.set` fields.
#:
#: The SET side of the protocol, like `FOUNTAIN_W7H_SET_FIELDS`, and graded per
#: field because nothing here has been written to a box yet. Names come from two
#: sources that agree: pypetkitapi's settings table (`homeMode`, `cameraInward`
#: marked T6, `cameraOff`, `noSound`, each 0/1), and T6 firmware 951's
#: `parse_recv_property_set_normal`, which looks all four up with
#: `cJSON_GetObjectItem` in that order and logs `set user_home_mode homeMode`,
#: `... camera_sta` (cameraOff), `... ptz_in_sta` (cameraInward) and `...
#: noSound`.
#:
#: **The value must be a JSON NUMBER.** Every one is read as cJSON `valueint`
#: (`lw v0,20(v0)`) — the opposite of `timezone` on the same parser, which reads
#: `valuestring` and makes a number a silent no-op. Here a string would be the
#: no-op.
#:
#: What the firmware does with them, as far as that one function shows:
#:
#:   * `cameraOff`, `cameraInward`, `noSound` are each stored into their own
#:     `g_config` slot when they differ from it, and nothing else happens in
#:     this function — no motor, no camera call. They read as OPTIONS of privacy
#:     mode, not as actions, which is also why they are not the `camera` and
#:     `microphone` settings under other names.
#:   * `homeMode` is gated. Unless a `g_config` flag is set or
#:     `pk_get_user_home_mode_err_code` returns -1, it logs `userHomeInfo_first_over
#:     (%d), not set homeMode` and RETURNS from the whole parser — so any field
#:     sent in the same write after it is dropped too. `ha/commands.py` sends one
#:     field per write, which keeps that from mattering. Past the gate it calls
#:     `pk_user_home_mode_set_mode_on` or `pk_WAN_send_ctrl_action_2_HMI(1, 12,
#:     0)`, depending on that error code again.
#:
#: Unverified on hardware: whether `cameraInward` alone turns the camera or
#: only takes effect with `homeMode` on, and what firmware 929 does at all (not
#: read). Hence `unverified` — named by firmware RE, never seen on our wire.
LITTER_T6_HOME_MODE_SET_FIELDS: dict[str, tuple[str, str]] = {
    "homeMode": ("privacy mode on/off", UNVERIFIED),
    "cameraInward": ("turn the camera inward in privacy mode", UNVERIFIED),
    "cameraOff": ("turn the camera off in privacy mode", UNVERIFIED),
    "noSound": ("turn the microphone off in privacy mode", UNVERIFIED),
}

#: Purobot Ultra state-report fields whose meaning is not settled.
#:
#: `cameraPosition` is on the wire: in the 2026-08-11 four-family capture's
#: `property/post`, and 2 in a T6 (fw 929) report. Probably the result of
#: `cameraInward`, but no value has ever been watched changing, so it is
#: published as the raw integer and nothing may label its values. Graded
#: `unverified` for its MEANING; its presence is not in doubt.
LITTER_T6_STATE_FIELDS: dict[str, tuple[str, str]] = {
    "cameraPosition": ("camera position, raw integer; values not decoded", UNVERIFIED),
}

#: The litter a box is told it is filled with (`settings.sandType`).
#:
#: The whole enum, from a controlled 1 -> 2 -> 3 -> 1 run through the app's own
#: picker. There is no 0: it was seeded as a default here for a long time and
#: served back to devices, which is a value outside their vocabulary — see
#: `devices/defaults.py::default_settings`.
SAND_TYPES: dict[int, str] = {
    1: "clay/ore",
    2: "tofu",
    3: "mixed",
}

#: What a `schedule[]` entry schedules.
#:
#: One array carries BOTH of a litter box's timed jobs and `type` is the only
#: thing telling them apart. Captured on our own T5 through proxy mode
#: (2026-08-09): the array held four `type: 0` entries, and adding a periodic
#: DEODORIZING time appended a fifth with `type: 1` — same array, same write.
#:
#: Worth writing down precisely because every source up to now, ours included,
#: recorded `type` as "observed as 0; semantics unknown". Anything that edits
#: this array must filter by `type` and merge back, or it silently deletes the
#: other job's schedule.
SCHEDULE_TYPES: dict[int, str] = {
    0: "cleaning",
    1: "deodorizing",
}

# Time units in the settings block, because they are not one unit and the field
# names do not tell you which is which:
#
#   * MINUTES since midnight -- every `*MultiRange` (`lightMultiRange`,
#     `toneMultiRange`, `distrubMultiRange`, `awDisturbMultiRange`,
#     `wlDisturbMultiRange`, `cameraMultiRange[].time`) and `schedule[].time`.
#     A range whose end is below its start crosses midnight and is valid; a
#     one-minute range ([0, 1]) is valid too, so nothing may "tidy" these.
#   * SECONDS since midnight -- `flushTime` and `waterChangeTime` on a W7H.
#     The same settings block, the other unit.
#   * SECONDS as a duration -- `stillTime` (120 is the app's "2 min") and
#     `autoIntervalMin`, WHOSE NAME SAYS MINUTES AND MEANS SECONDS: PetKit's
#     app writes 300 for the UI's 5-minute minimum and 7200 for its 2-hour
#     maximum. See `ha/entities/selects.py`, where reading the name cost every
#     litter box a repeat-cleaning interval 60x shorter than the one chosen.
#
# All of them are LOCAL time; a T5 entry set at 14:50 in UTC+2 came out as 890.

#: A feeder's scheduled meals, which are a shape of their own.
#:
#: `dev_feed_get` answers with `{schedule: [...], nextTick, latest}`, where each
#: `schedule[]` entry is a GROUP of meals sharing weekdays:
#:
#:     {"re": "1,2,3,4,5,6,7", "it": [{"id": .., "t": .., "a1": .., "a2": ..}],
#:      "itemJsonString": "<the same it, as a string>"}
#:
#: Read out of a D4SH 867 `ctrl`, `pk_schmg_parse_schedule` in
#: `schedule_ctrl.c`: it looks up `result`, `schedule`, `latest`, then per group
#: `re` and `it`, then per item `id`, `t`, `a1` and `a2`. Its own log line names
#: what those become — `schdl_item[%d]:id = %7s,amount_l=%d,amount_r=%d,
#: time=%d,repeats=%d` — so `a1`/`a2` are the per-hopper portions, the same pair
#: a `feed_realtime` carries on this model, and `re` is the group's weekdays.
#:
#: The single-hopper D4H/D4H2 carries `a` instead — one amount, no per-hopper
#: split — exactly as it reads `amount` where the Dual-Hopper reads
#: `amount1`/`amount2` from a `feed_realtime` (`utils/const.py`,
#: `ha/commands.py::_feed`). Confirmed on a D4H2 (867): a cloud-made schedule
#: with `a` in both `it[]` and `latest[]` dispensed, while `a1`/`a2` ran the
#: cycle and put out nothing — `real_amount: 0, err_code: 8` (FEED_RESULT[8],
#: "failed (nothing dispensed)"). So the amount key is
#: PER MODEL and never both: `a` on a single hopper, `a1`/`a2` on a dual. The
#: two never convert — `a` is the device's own unit (÷ a config constant, like
#: realtime `amount`), not the portions a hopper counts.
#:
#: `it` arrived POPULATED on 2026-08-12 — 21 proxied `dev_feed_get` responses
#: from the real cloud to a D4SH with meals set. They settle what the earlier
#: firmware read could not:
#:
#:   * The UNIT OF `t` IS SECONDS since local midnight — `n_46560` fired at
#:     12:56:00 — NOT the minutes every other schedule time on these devices
#:     counts (the litter box's `schedule[].time`, confirmed on our T5, is
#:     minutes). The id is `n_<that same seconds value>`.
#:   * `latest[]` holds the concrete feeds firing TODAY OR TOMORROW, id
#:     `s_YYYYMMDD_<secs>` (an instance of a recurring meal) or `d_...` (a
#:     one-off), with `t` a countdown in seconds from now, floored, recomputed
#:     every poll. `nextTick` is the countdown of the last `latest` entry, and
#:     the constant 86340 when `latest` is empty.
#:   * `itemJsonString` is NOT read by this parser. It is written alongside
#:     `it` anyway, because that is what the real cloud sends (keys in
#:     alphabetical order) and there is no reason to hand the device a payload
#:     a shape narrower than the one it knows.
FEED_SCHEDULE_ITEM_KEYS = ("id", "t", "a", "a1", "a2")

#: The weekday numbering PetKit uses everywhere a schedule names days:
#: `schedule[].repeats`, `cameraMultiRange[].rpt` and their siblings.
#:
#: SUNDAY IS 1. Confirmed twice over: a controlled CRUD run on a T6 (01:11
#: Sunday -> `"1"`, 02:22 Monday -> `"2"`, 03:33 Saturday -> `"7"`), and on our
#: own T5, where a deodorizing entry set for every day EXCEPT Monday came out as
#: `"1,3,4,5,6,7"`. Every schedule this add-on serves by default repeats on all
#: seven days, so the convention has never mattered and has never been checked —
#: which is exactly how it would have been got wrong the first time a UI let
#: somebody pick one day.
WEEKDAY_NAMES: dict[int, str] = {
    1: "Sunday",
    2: "Monday",
    3: "Tuesday",
    4: "Wednesday",
    5: "Thursday",
    6: "Friday",
    7: "Saturday",
}

#: A FOUNTAIN's `action` is a different enum in the same field.
#:
#: This table exists because the one above was being applied to it. A W7H
#: `work_start` carries `action` (its content is
#: `{"pos","reason","item_id","action"}`), so `mode_from="action"` resolved,
#: and a refill rendered as "Odor removal - work started" — litter-box
#: vocabulary on a device that has no litter.
#:
#: Read out of W7H 456 `ctrl`. `work_start_event_detect` branches on the action
#: byte and each branch names itself, both in its log line and in the still it
#: grabs: `cmp #1` -> "get start event ---> flush water", `/tmp/fPro_flushStart.jpeg`;
#: `cmp #5` -> `/tmp/fPro_changeStart.jpeg`; everything else falls through to
#: "get start event ---> add water", `/tmp/fPro_addStart.jpeg`.
#:
#: So 1 and 5 are named by the firmware. 2 and 3 are not: both reach the event
#: detector's default branch. Their names come from the official app instead
#: (`FOUNTAIN_W7H_APP_ACTIONS`), which sends 2 for Refill and 3 for Drain — so
#: a `work_start` echoing either is that job. That the echo carries the value
#: the app sent is inferred from 2, which arrives after a refill.
#:
#: 4 is not named by the firmware either (it too reaches the default branch of
#: `work_start_event_detect`), but the app names it: a second capture of the
#: official app (`FOUNTAIN_W7H_DEEP_CLEAN_CAPTURE`) has "Deep clean" sending
#: `start_action` 4, the device echoing `work_start {"action":4,"reason":2}`,
#: and `workState.workMode` 4 for the whole cycle.
FOUNTAIN_W7H_WORK_MODES: dict[int, str] = {
    1: "flush",            # confirmed: firmware branch `fPro_flushStart`
    2: "refill",           # inferred: app sends 2 for Refill, echo seen after one
    3: "drain",            # inferred: app sends 3 for Drain, echo assumed like 2
    4: "deep clean",       # confirmed: app sends 4 for Deep clean, echo captured
    5: "water change",     # confirmed: firmware branch `fPro_changeStart`
}

#: Where the W7H rows below come from, when they say "the app capture".
#:
#: A proxy capture of PetKit's official app driving a real W7H (firmware 456)
#: on 2026-10-04, read as the `thing.service.*` downlink the cloud sent for each
#: control the app offers. Every screen was walked: settings, "More", camera
#: basics, privacy, smart detection, voice, signal lights, refill, flush and
#: water change.
FOUNTAIN_W7H_APP_CAPTURE = "capture of the official app, 2026-10-04, fw 456"

#: A second capture of the same app and firmware, by another owner (2026-11,
#: proxy mode), which walked the one screen the first did not: Deep clean, and
#: the "I've cleaned it. Start circulating" prompt that follows a failed one.
#: Everything about the deep clean in this file rests on it.
FOUNTAIN_W7H_DEEP_CLEAN_CAPTURE = "capture of the official app, 2026-11, fw 456"

#: The `start_action` values the official app sends a W7H, graded.
#:
#: Unlike `FOUNTAIN_W7H_START_ACTIONS` this is not what the firmware accepts but
#: what the app USES — the only four jobs it offers. 1-3 are confirmed by
#: `FOUNTAIN_W7H_APP_CAPTURE`, 4 by `FOUNTAIN_W7H_DEEP_CLEAN_CAPTURE`:
#:
#:   * 1 is "Drain & flush" (the firmware's own `fPro_flushStart` branch);
#:   * 2 is "Refill" — confirmed, where the firmware alone could only say the
#:     value is let through;
#:   * 3 is "Drain". After it the app says the FlowLift module stays raised
#:     until a Refill is run, so a Drain on its own leaves the fountain empty
#:     and lifted.
#:   * 4 is "Deep clean". It needs boiling water poured in by hand; without it
#:     the device aborts and latches `err.cycM`
#:     (`FOUNTAIN_W7H_DISINFECT_RESULTS`).
#:
#: Nothing may build a `start` for a W7H outside this table: see
#: `FOUNTAIN_W7H_START_ACTIONS_CRASH` for what happens when something did.
FOUNTAIN_W7H_APP_ACTIONS: dict[int, tuple[str, str]] = {
    1: ("drain & flush", CONFIRMED),
    2: ("refill", CONFIRMED),
    3: ("drain", CONFIRMED),
    4: ("deep clean", CONFIRMED),
}

#: Every `start_action` a W7H accepts, and nothing else.
#:
#: `_pki_deal_app_ctrl_start_evt` (W7H 456 `ctrl`) opens with an explicit
#: whitelist — a `cmp`/`beq`/`bgt` chain over exactly these twenty values. A
#: value outside it returns without touching the work queue: no reply, no
#: error, no log. That is worth writing down precisely because it is
#: unobservable from here; a command with a wrong action looks identical to a
#: device that never got it.
#:
#: Only `start` is filtered this way. `stop_action`, `end_action` and
#: `continue_action` are forwarded whatever they carry (the one exception being
#: `continue_action == 103`, which the firmware rewrites into an end), and
#: `power_action` takes only 0 and 1 down a path of its own.
FOUNTAIN_W7H_START_ACTIONS = frozenset({
    1, 2, 3, 4, 5, 7, 9, 10, 11, 12, 15, 16, 32, 100, 101, 102, 103, 104, 105, 106,
})

#: The two of those twenty that are not work at all.
#:
#: 32 is the camera: its branch calls the camera in/out handler and logs
#: "camera in/out runing". 7 leaves `pk_hmi_set_ctrl_evt_2_app` by a different
#: exit than every other value (`cmp r4,#7`), onto a different message queue.
#: Neither belongs behind a button labelled with a cleaning cycle.
FOUNTAIN_W7H_START_ACTIONS_NOT_WORK = frozenset({7, 32})

#: Accepted by the whitelist above, and KNOWN TO CRASH the device. Never send.
#:
#: `start_action: 5` is what our "Water Change" button sent. The official app
#: has no control that sends it (`FOUNTAIN_W7H_APP_ACTIONS`), and on a real W7H
#: (fw 456) it took the device down 3 times out of 3 — 2026-09-27 22:16 and
#: 22:17, 2026-10-02 22:21 UTC: the MQTT session dropped within 8 ms of the
#: publish, the next boot reported `reboot_reason=3` (the watchdog's
#: `reboot -f` on "ctrl err"), and the device signed up again 30-75 s later.
#: Graded `confirmed`: the evidence is the crash, not a reading of the code.
#:
#: It stays in `FOUNTAIN_W7H_START_ACTIONS` because that set is the firmware's
#: literal accept list, and being accepted is exactly what makes it dangerous —
#: the value gets past the gate and into a job that kills `ctrl`.
#:
#: A hypothesis, not a fact: 5 is the work mode the firmware names "water
#: change" (`fPro_changeStart`), so it may be the INTERNAL job behind the
#: scheduled water change (`autoWaterChange` + `waterChangeTime`), which the
#: device starts itself with whatever state it sets up first — state an
#: app-style command does not provide.
FOUNTAIN_W7H_START_ACTIONS_CRASH: dict[int, tuple[str, str]] = {
    5: ("crashes ctrl (watchdog reboot, reboot_reason=3)", CONFIRMED),
}

#: The W7H's `property.set` fields as the official app writes them, graded,
#: with what a value means. All `confirmed` by `FOUNTAIN_W7H_APP_CAPTURE`.
#:
#: Two things here are not what this add-on used to believe:
#:
#:   * `fountainTime` and `sleepTime` are MINUTES, 1-60 — the app's pickers run
#:     1-60 min and the captured values were 15, 28 and 60. They were HOURS
#:     1-24 here, so "12" meant something different to each side.
#:   * `volume` runs 1-9 on the app's slider (captured 1, 9 and 2); 0 is not
#:     something the app can send.
#:
#: The three `*MultiRange` fields carry the JSON-STRING shape every range field
#: does (`devices/base.py::encode_multi_range`), e.g.
#: `"{\"awDisturbMultiRange\":[[0,600]]}"`, MINUTES since local midnight.
#:
#: They are NOT in `FOUNTAIN_W7H_SET_FIELDS`, and that is not a conflict between
#: the two sources but a gap in one: that map lists the scalar
#: `===== set X (%d) =====` handlers, and no range field of any model is among
#: them — on every model the ranges reach the device through the same
#: `property.set` (proven on a T5, 2026-08-09) and through `dev_multi_config`,
#: by a parser that map does not cover. Which W7H function reads them has not
#: been named. The SHAPE is what the capture settles, and is what is graded.
FOUNTAIN_W7H_APP_SET_FIELDS: dict[str, tuple[str, str]] = {
    "fountainMode": ("0 do not flow, 1 continuous, 2 intermittent, "
                     "3 motion-activated", CONFIRMED),
    "fountainTime": ("intermittent flow period, minutes 1-60 (15, 28, 60 seen)",
                     CONFIRMED),
    "sleepTime": ("intermittent pause period, minutes 1-60 (15, 28, 60 seen)",
                  CONFIRMED),
    "volume": ("speaker volume, 1-9 (1, 9, 2 seen)", CONFIRMED),
    "addWaterSwitch": ("auto refill, 0/1", CONFIRMED),
    "awDisturbMode": ("refill do-not-disturb, 0/1", CONFIRMED),
    "awDisturbMultiRange": ("refill do-not-disturb window, [[start, end]] "
                            "minutes ([[1140, 660]] and [[0, 600]] seen)", CONFIRMED),
    "wlDisturbMode": ("signal-lights do-not-disturb, 0/1", CONFIRMED),
    "wlDisturbMultiRange": ("signal-lights do-not-disturb window, minutes "
                            "([[0, 540]] seen)", CONFIRMED),
    "toneMode": ("voice do-not-disturb, 0/1", CONFIRMED),
    "toneMultiRange": ("voice do-not-disturb window, minutes ([[0, 1440]] seen)",
                       CONFIRMED),
    "manualLock": ("child lock, 0/1", CONFIRMED),
    "lightMode": ("indicator light, 0/1", CONFIRMED),
    "cleanWaterLackLight": ("low clean water light, 0/1", CONFIRMED),
    "cleanWaterEmptyLight": ("empty clean water light, 0/1", CONFIRMED),
    "wasteWaterFullLight": ("waste tank full light, 0/1", CONFIRMED),
    "petDetection": ("pet detection, 0/1", CONFIRMED),
    "drinkDetection": ("drink detection, 0/1", CONFIRMED),
    "autoWaterChange": ("scheduled water change, 0/1", CONFIRMED),
    "waterChangeTime": ("water change time, seconds since midnight (30600 seen)",
                        CONFIRMED),
    "waterChangeCycle": ("water change every N days (4 seen)", CONFIRMED),
    "autoFlush": ("scheduled flush, 0/1", CONFIRMED),
    "flushTime": ("flush time, seconds since midnight (39600 seen)", CONFIRMED),
    "systemSoundEnable": ("voice prompts, 0/1", CONFIRMED),
    "microLight": ("microphone indicator light, 0/1", CONFIRMED),
    "timeDisplay": ("timestamp on video, 0/1", CONFIRMED),
    "smartFrame": ("pet tracking, 0/1", CONFIRMED),
}

#: Set handlers the W7H's `ctrl` has (`FOUNTAIN_W7H_SET_FIELDS`) that the
#: official app never offers on any of its screens (`FOUNTAIN_W7H_APP_CAPTURE`).
#:
#: A handler existing says the firmware would take a write; it does not say the
#: hardware does anything with it, or that the app's owner can ever have seen
#: the setting. Nothing here publishes an entity for these. The `power` service
#: is in the same position: accepted by `parse_service_invoke_msg`, offered by
#: no screen of the app.
FOUNTAIN_W7H_SET_FIELDS_NOT_IN_APP = frozenset({
    "heaterSwitch", "vomitDetection", "wifiLightAssist", "disturbMode",
})


def work_modes_for(device_type: str | None = None) -> dict[int, str]:
    """The `action`/`workMode` enum for this device model.

    Per family for the same reason NS1's numeric codes are per category: the
    field name is shared, the vocabulary is not. Keyed on `FOUNTAIN_NEXT_GEN`
    rather than the whole fountain category, because these values came out of
    one model's firmware and a Bluetooth EverSweet has none of those jobs.

    Defaults to the litter table, which is what every caller assumed back when
    there was only one.
    """
    if (device_type or "").lower() in FOUNTAIN_NEXT_GEN:
        return FOUNTAIN_W7H_WORK_MODES
    if (device_type or "").lower() == "t4":
        return {**WORK_MODES, T4_LITTER_CALIBRATION_MODE: "litter calibration"}
    return WORK_MODES


#: `state.disinfectState` during a W7H deep clean (capture 2026-11, fw 456):
#: 1 (+0 s) -> 2 (+6 s) -> 3 (+24 s, `disinfectTime` becomes the epoch of that
#: moment) -> 0 when the soak ends. The soak lasted exactly 300 s in the one
#: cycle seen. 0 and 3 are confirmed; 1 and 2 are both "preparing" because
#: nothing tells them apart (inferred). heat* stayed 0 throughout on a unit
#: with `heatInstall: 0`. The device sends no countdown.
FOUNTAIN_W7H_DISINFECT_STATES: dict[int, str] = {
    0: "idle",
    1: "preparing",
    2: "preparing",
    3: "soaking",
}

#: `content.result` of `disinfect_over` / fountain HTTP 12. Its own vocabulary,
#: like the feeder's: NOT the litter RESULT table (where 2 is "failed").
#:    0  confirmed: full cycle watched end to end, err "".
#:    2  inferred: start, work_start and this event in the same second while
#:       err.cycM was latched; err "cycM".
#:   16  inferred: ~28 s in, err "cycM". The label is the APP's wording
#:       (boiling water is poured in by hand); the firmware never measured a
#:       temperature (`heatInstall` 0), so how it decides is unknown. This
#:       abort LATCHES cycM.
FOUNTAIN_W7H_DISINFECT_RESULTS: dict[int, str] = {
    0: "completed",
    2: "refused (pump fault active)",
    16: "aborted (water not hot enough)",
}

PHASE_ACTIVE = "active"
PHASE_PAUSED = "paused"
PHASE_RESETTING = "resetting"

#: workProcess is two digits: the tens digit is the phase, the units digit a
#: detail (22 means paused with a safeWarn reason).
#:
#: Read off a Pura Max 2 (T4 fw 1.652, MQTT, 2026-12-23, issue #197), beside the
#: event each came with: 10 `work_start`, 11 and 14 `work_continue`, 21 and 22
#: `work_suspend`, 31 `stop_start` on the way out of maintenance.
WORK_PROCESS_PHASE: dict[int, str] = {
    1: PHASE_ACTIVE,
    2: PHASE_PAUSED,
    3: PHASE_RESETTING,
    4: PHASE_PAUSED,
}

#: Two more values came from that T4 with workProcess 22, and are left out
#: because nothing says what they mean: 32768, for 5 s in the middle of a dump,
#: and 524288, entering maintenance while a `hallB` error was active.
SAFE_WARN: dict[int, str] = {
    0: "pet approaching",
    1: "pet entered",
    3: "cover opened",
}

#: `SAFE_WARN` as the app API's `pause_reason`. Spelled out rather than derived
#: from the labels: released apps match on these, and a label may be reworded.
SAFE_WARN_KEYS: dict[int, str] = {
    0: "pet_approaching",
    1: "pet_entered",
    3: "cover_opened",
}


def work_process_phase(process: int | None) -> str | None:
    """The phase a `workProcess` is in, None for a value that names none."""
    return WORK_PROCESS_PHASE.get(process // 10) if process is not None else None


def pause_reason(process: int | None, warning: int | None) -> str | None:
    """The `SAFE_WARN_KEYS` key of a pause, None when it has none we know.

    Only a workProcess ending in 2 carries a reason: `SAFE_WARN` has a 0, and
    a box paused for another cause must not read "pet approaching" from one.
    """
    if process is None or warning is None or process % 10 != 2:
        return None
    return SAFE_WARN_KEYS.get(warning)


# --- NS5, followed over time: a litter box's cycle (`events/cycles.py`) ------

MAINTENANCE_MODE = 9

#: The modes that are a cycle of the mechanism, with an end to wait for. Not 6,
#: 7 and 8: two are the reset of a counter, over as it starts (and 8 is a
#: conflict, see `LITTER_START_ACTIONS`), and 7 is a light, which runs beside a
#: cycle and whose end a T4 never reports.
LITTER_CYCLE_MODES = frozenset({0, 1, 2, 3, 4, 5, MAINTENANCE_MODE})


def litter_cycle_modes(device_type: str | None) -> frozenset[int]:
    """`LITTER_CYCLE_MODES` for a model: on a T4, 6 is its litter calibration."""
    if (device_type or "").lower() == "t4":
        return LITTER_CYCLE_MODES | {T4_LITTER_CALIBRATION_MODE}
    return LITTER_CYCLE_MODES


#: The modes a completion can close, by its `done_word`. `reset` closes two:
#: leaving maintenance ends in a `reset_over` too (HTTP code 7 on a T5).
LITTER_CYCLE_DONE: dict[str, frozenset[int]] = {
    "cleaning": frozenset({0}),
    "litter empty": frozenset({1}),
    "deodorizing": frozenset({2}),
    "reset": frozenset({3, MAINTENANCE_MODE}),
    "leveling": frozenset({4}),
    "levelling": frozenset({4}),
    "litter correction": frozenset({5}),
    "litter calibration": frozenset({T4_LITTER_CALIBRATION_MODE}),
}

#: The phase each step event means by itself, for a message that carries no
#: workProcess. HTTP 4 and 13 are not here: which of them is the pause and which
#: the resume is not known, and the state sent with them says it anyway.
LITTER_STEP_PHASE: dict[str, str] = {
    "work_suspend": PHASE_PAUSED,
    "work_continue": PHASE_ACTIVE,
    "stop_start": PHASE_RESETTING, "14": PHASE_RESETTING,
    "stop_suspend": PHASE_PAUSED, "15": PHASE_PAUSED,
    "stop_continue": PHASE_RESETTING, "16": PHASE_RESETTING,
}

CYCLE_COMPLETED = "completed"
CYCLE_CANCELED = "canceled"
CYCLE_FAILED = "failed"
CYCLE_UNKNOWN = "unknown"

#: A deodorizing's own `result`: it ran, for half as long. On a T4 (fw 1.652) the
#: device's own times put 17 of them at 30-31 s and 30 that ended in 0 at 61-62 s,
#: with no fault named. The box sends the short one as it starts cleaning up after
#: a visit and a full one when the cleaning is over (one short one, on
#: 2026-11-30, came last). Inferred: no source names the value.
SPRAY_SHORT_RESULT = 6

#: `result` of a cleaning, emptying, leveling or deodorizing completion, as the
#: app API's four outcomes. `decode.RESULT` words the same values for people:
#: 1 "terminated" is a cycle ended early without a fault, so canceled here, and
#: 4 one the full waste bin stopped, so failed.
_CYCLE_RESULTS: dict[int, str] = {
    0: CYCLE_COMPLETED,
    1: CYCLE_CANCELED,
    2: CYCLE_FAILED,
    3: CYCLE_CANCELED,
    4: CYCLE_FAILED,
}

#: A `reset_over`'s own `result`: maintenance left normally. It closed both
#: sessions seen (a T5 over HTTP, a T4 over MQTT): inferred.
RESET_LEFT_RESULT = 5

#: The cycle results for a `reset_over`, whose `result` is another vocabulary.
#: The 2 a T6 sent is not placed, so it reads as unknown.
_RESET_RESULTS: dict[int, str] = {0: CYCLE_COMPLETED, RESET_LEFT_RESULT: CYCLE_COMPLETED}


def litter_cycle_result(mode: int, result: object, device_type: str | None = None) -> str:
    """How a cycle of `mode` ended, from its completion's own `result`."""
    value = to_int(result, None)
    if value is None:
        return CYCLE_UNKNOWN
    if mode in LITTER_CYCLE_DONE["reset"]:
        return _RESET_RESULTS.get(value, CYCLE_UNKNOWN)
    if mode == T4_LITTER_CALIBRATION_MODE and (device_type or "").lower() == "t4":
        return CYCLE_COMPLETED if value in T4_LITTER_CALIBRATION_RESULTS else CYCLE_UNKNOWN
    if mode in LITTER_CYCLE_DONE["deodorizing"] and value == SPRAY_SHORT_RESULT:
        return CYCLE_COMPLETED
    return _CYCLE_RESULTS.get(value, CYCLE_UNKNOWN)


# --- NS6: feeder dispensing sub-fields -------------------------------------

#: Where a finished feed says what it put out, per hopper; `None` is the
#: unsuffixed field. A Dual-Hopper (D4SH, confirmed on code 4 over HTTP and
#: `feed_over` over MQTT) reports `real_amount1`/`real_amount2`, in PORTIONS
#: (a D4S reported `real_amount2: 2` for a two-portion feed). Single-hopper
#: firmware reports `real_amount` (a D4H, upstream issue #36; a D4H2, issue
#: #2's mirror), in the device's own unit, the one its `amount` is asked in,
#: which is not portions. The camelCase spellings are the cloud model's, read
#: alongside as `normalize._accumulate_feed_totals` reads them.
#:
#: A meal that put out nothing still reports the field: 0 beside an
#: `err_code` (8, or 10 for a skipped D4H meal), and -1 when the firmware
#: skipped the motor (`FEED_RESULT` 9). Both are "nothing came out", which is
#: 0, not unknown. Code 2 (`{id, day, manual, time, online_state, eat_video,
#: state}`) carries none of these, so a meal it closes has no amount at all.
FEED_AMOUNT_KEYS: dict[str | None, tuple[str, ...]] = {
    None: ("real_amount", "realAmount"),
    "1": ("real_amount1", "realAmount1"),
    "2": ("real_amount2", "realAmount2"),
}

FEED_SRC: dict[int, str] = {
    1: "scheduled",
    3: "manual (app)",
    4: "manual (button)",
}

#: 8 is INFERRED and rests on a single observation, so it is worded for what was
#: seen rather than for what it might mean. A D4SH answered a `feed_realtime`
#: carrying `amount` — a field that model does not read — with a completed feed
#: cycle, `real_amount1: 0`, `real_amount2: 0` and `err_code: 8` (issue #2).
#: The owner then watched every later feed and never saw 8 again, including the
#: ones that dispensed normally. So it accompanies a feed that put out nothing;
#: whether it names the cause or only the outcome is not settled.
#: Keyed by `content.result` in a feed_over event. NOT `err_code` — the two are
#: parallel fields that carry different things (`err_code` names the fault,
#: `result` names the outcome).
#:
#: Grading per value:
#:   0  confirmed — normal completion, amounts > 0
#:   3  inferred — co-occurs with err_code=4 and zero amounts (capture 2026-08-11)
#:   7  inferred — co-occurs with err_code=7 (two captures)
#:   8  inferred — co-occurs with err_code=8, single observation (issue #2)
#:   9  inferred — firmware sets real_amount=-1 and skips the motor (disasm
#:      0x426e40), every capture has food1=0/food2=0
#:  10  conflicted — every capture carries surplus_standard=1, firmware reads a
#:      config field before the branch (disasm 0x427be0), likely surplus control.
#:      But a D4SH (fw 916, Moderate surplus control) closed a 2+2-portion meal
#:      with `result: 10, real_amount1: 2, real_amount2: 1`: food came out, so it
#:      was not skipped (hopper 2 ran dry in the same report). "Skipped" holds
#:      only when nothing was dispensed -- see `feed_outcome`.
#:  11  unverified — observed on a live D4SH, not yet traced in disassembly
FEED_RESULT: dict[int, str] = {
    0: "completed",
    3: "blocked (outlet obstructed)",
    7: "failed (error 7)",
    8: "failed (nothing dispensed)",
    9: "skipped (hoppers empty)",
    10: "skipped (bowl not empty)",
    11: "failed (empty run)",
}

#: `(result, err_code)` pairs whose outcome is not the one `result` alone
#: names, mapped to the `FEED_RESULT` key that does name it.
#:
#: (8, 10) inferred — a D4H (fw 867) skipping a scheduled meal because the bowl
#:     was not empty reports `result: 8, err_code: 10, real_amount: 0` with
#:     `surplus_standard: 2` (upstream issue #36, one owner's capture). That is
#:     the surplus-control skip a D4SH reports as `result: 10`, not a failed
#:     dispense, and labelled from `result` alone it read "failed (nothing
#:     dispensed)" on every meal the feeder rightly held back. A D4SH (fw 916)
#:     sends the same pair: 65 meals in 45 days, each with the bowl at or over
#:     the threshold of its Surplus Level (`state_tables.FEEDER_NEXT_GEN_FIELDS`).
FEED_RESULT_BY_ERR_CODE: dict[tuple[int, int], int] = {
    (8, 10): 10,
}


def feed_result(content: dict) -> int | None:
    """The `FEED_RESULT` key for a finished feed, None without a `result`.

    `err_code` is considered, and so is what came out. `result: 0` is a cycle
    that ran to its end, not food in the bowl: a D4SH (fw 916, 2026-12-21)
    closed a manual feed with `result: 0, err_code: 8` and 0 portions from both
    hoppers, and its owner pressed again a minute later. The same pair beside
    2+2 portions (three meals of that week) is a meal served, so only the
    amounts tell the two apart.
    """
    result = to_int(content.get("result"), None)
    if result is None:
        return None
    err_code = to_int(content.get("err_code"), None)
    if result == 0 and err_code and feed_dispensed(content) == 0:
        return FEED_RESULT_NOTHING_DISPENSED
    return FEED_RESULT_BY_ERR_CODE.get((result, err_code), result)


#: `FEED_RESULT[8]`: the cycle ran and put out nothing.
FEED_RESULT_NOTHING_DISPENSED = 8

#: `FEED_RESULT` keys that say nothing came out. A feed reporting one of them
#: beside a positive `real_amount*` contradicts its own label.
FEED_RESULT_NOTHING_OUT = frozenset({9, 10})


def feed_dispensed(content: dict) -> float | None:
    """Portions (or device units) a finished feed put out, None if it says nothing."""
    amounts = [to_float(content.get(key), None)
               for keys in FEED_AMOUNT_KEYS.values() for key in keys if key in content]
    amounts = [a for a in amounts if a is not None]
    return sum(max(a, 0) for a in amounts) if amounts else None


def _empty_hoppers(state: dict | None) -> str | None:
    """Which hoppers a feed's own state report calls empty, None for neither."""
    empty = [n for n in ("1", "2") if to_int((state or {}).get(f"food{n}"), None) == 0]
    return ("hoppers empty" if len(empty) == 2 else f"hopper {empty[0]} empty") if empty else None


def feed_outcome(content: dict, state: dict | None = None) -> tuple[str, str] | None:
    """A finished feed's outcome as (text, grade), None without a `result`.

    `result` read through `FEED_RESULT` with `err_code` considered. A meal that
    put food out and yet did not end in 0 is "incomplete": three are on record,
    all from a D4SH, and in each the hopper that served short was reported empty
    by the same message (`state.food1`/`food2` 0). That is what is said when
    `state` says it, graded INFERRED; the numbers alone would not do, being
    different each time:

        result 1    0+1 portions   food2 = 0   (2026-12-05)
        result 10   2+1 portions   food2 = 0   (2026-12-05)
        result 9    1+2 portions   food1 = 0   (2026-12-29)

    Without it, "incomplete" keeps the raw number, graded CONFLICTED, for the
    outcomes whose name says nothing came out: the amounts disprove those.
    """
    result = to_int(content.get("result"), None)
    if result is None:
        return None
    key = feed_result(content)
    name = FEED_RESULT.get(key)
    dispensed = (feed_dispensed(content) or 0) > 0
    why = _empty_hoppers(state) if dispensed and key != 0 else None
    if why is not None:
        return f"incomplete ({why})", INFERRED
    if name is None:
        return f"result {result}", UNVERIFIED
    if key in FEED_RESULT_NOTHING_OUT and dispensed:
        return f"incomplete (result {result})", CONFLICTED
    return name, CONFIRMED


# --- NS7: err{} fault bits -------------------------------------------------
# A state report carries an `err` OBJECT of named 0/1 bits, and the names are
# per device family exactly as NS1's numeric codes are. Without a table the
# Error sensor reads `taryF,cycL` — the device's own abbreviations, which say
# nothing to the person whose fountain has stopped.
#
# Only what a source names is listed. A bit with no entry falls back to its raw
# name rather than being dropped, so an unknown fault is still visible.

#: W7H (EverSweet Ultra AI). Two groups, one table, because both reach the same
#: Error sensor.
#:
#: The first eighteen are the `err{}` bits of a `property/post`. That set is
#: closed: the key list the payload builder walks is a single literal run in
#: W7H 456 `ctrl`, and it holds exactly these eighteen names — matching, name
#: for name, the `err` block of a real capture from the same device.
#:
#: The last seven never appear in `err{}` at all. They live in a separate run
#: (`cameraN|tankCU|tankDU|tankCL|tankDF|ptcU|tankL`) and are the content
#: strings an `error_start` EVENT carries. All twenty-five are referenced from
#: one code-to-name mapper, which is what says they are one vocabulary.
#:
#: The suffixes are regular, which is how the tank ones are readable at all:
#: L = missing/not detected, M = malfunction, U = not installed, F = full,
#: O = removed, D = detection. C is the clean tank and D the dirty one — the
#: same C/D split as the hall switches.
#:
#: Note the firmware's own spelling: "tary", not "tray". Kept verbatim, because
#: the key has to match what the device sends.
FOUNTAIN_W7H_ERROR_FLAGS: dict[str, str] = {
    # `err{}` bits — the closed set a property/post can carry
    "DC": "DC power fault",
    "mcu": "MCU communication fault",
    "rtc": "Clock fault",
    "cameraL": "Camera offline",
    "cameraE": "Camera error",
    "taryD": "Tray detection fault",
    "taryL": "Tray missing",
    "taryF": "Tray full",
    "taryO": "Tray removed",
    "ptcL": "Heater not detected",
    "ptcM": "Heater fault",
    "valveL": "Valve did not arrive",
    "valveE": "Valve error",
    "valveN": "Valve timeout",
    "cycL": "Circulation pump stalled",
    # Latches after a failed deep clean (capture 2026-11, fw 456) and survives
    # a reboot; only `thing.service.reset_cycle_pump` clears it (ha/commands.py),
    # after which pumpState goes 2 -> 0 and an error-over (HTTP 2) arrives.
    "cycM": "Circulation pump fault",
    "repL": "Refill pump stalled",
    "repM": "Refill pump fault",
    # `error_start` content strings — never bits, only events
    "tankCU": "Clean water tank not installed",
    "tankDU": "Waste tank not installed",
    "tankCL": "Clean water tank low",
    "tankDF": "Waste tank full",
    "ptcU": "Heater not installed",
    # Same table, no suffix that the others explain. Rendered rather than
    # dropped, but named as little as the evidence allows.
    "cameraN": "Camera fault (cameraN)",
    "tankL": "Tank level low (tankL)",
}

#: Wire names the W7H's `ctrl` registers a settings handler for, from the
#: reverse-engineered map supplied 2026-07-31 (`wire_to_set_handler`).
#:
#: This is the SET side of the protocol, and it is worth writing down because
#: nothing on our side can detect getting it wrong. A `property.set` naming a
#: field the firmware has no handler for is accepted by the broker, delivered,
#: and silently dropped by the device — no error, no reply, no change. From
#: here that is indistinguishable from a device that is not listening, which is
#: exactly the report this list exists to make impossible.
#:
#: It is also why `pause_fountain`/`resume_fountain` are not published for a
#: W7H: they wrote `power`, which is absent here.
#:
#: The map gives the wire name and the handler it dispatches to; only the wire
#: name matters to us, so only that is kept. Five differ from the handler
#: (`timeDisplay`->`timestamp_enable`, `microphone`->`mic_enable`,
#: `camera`->`camera_enable`, `night`->`irlight_enable`,
#: `logSwitch`->`log_upload`), which is precisely the trap: the handler name is
#: NOT what goes on the wire.
FOUNTAIN_W7H_SET_FIELDS = frozenset({
    "addWaterMode", "addWaterSwitch", "autoFlush", "autoWaterChange",
    "awDisturbMode", "camera", "cleanWaterEmptyLight", "cleanWaterLackLight",
    "disturbMode", "drinkDetection", "flushCycle", "flushIntensity",
    "flushTime", "fountainMode", "fountainTime", "heaterSwitch", "language",
    "lightAssist", "lightMode", "logSwitch", "manualLock", "microLight",
    "microphone", "night", "petDetection", "sleepTime", "smartFrame",
    "systemSoundEnable", "timeDisplay", "timezone", "toneMode", "upload",
    "volume", "vomitDetection", "wasteWaterFullLight", "waterChangeCycle",
    "waterChangeTime", "wifiLightAssist", "wlDisturbMode",
})

#: Family -> that family's flag names, most specific first.
#:
#: Keyed on a codename set, not a category. The one table we have describes the
#: W7H's mechanism — tray, lift valve, two tanks, two pumps — so answering a
#: W5's `err{}` out of it would name parts that fountain does not have. Litter
#: boxes and feeders send an `err` object too, but no source names their bits,
#: so they are absent here and their flags render raw: the honest state, and
#: the reason the lookup below falls back rather than raising.
#: D4SH (camera feeder) error flags, from the `err{}` object in a state report.
#: Confirmed on a live D4SH (fw 248, capture 2026-08-11): every state report
#: carries these 7 keys (plus `serial` when the MCU serial link faults).
FEEDER_CAMERA_ERROR_FLAGS: dict[str, str] = {
    "DC": "DC power fault",
    "sys": "System fault",
    "rtc_c": "Clock fault",
    "moto": "Motor fault",
    "blk_f": "Food outlet blocked",
    "blk_d": "Dispensing blocked",
    "camera": "Camera fault",
    "serial": "Serial communication fault",
}

#: The warnings in a Bluetooth fountain's status block, as `devices/ble/ctw3.py`
#: then `w5.py` name them. Bytes of a status, not an `err{}` object, but they are
#: read the same way: a name that is raised or not. What a breakdown covers is
#: said nowhere.
BLE_FOUNTAIN_ALERT_FLAGS: dict[str, str] = {
    "lackWarning": "Water low",
    "breakdownWarning": "Breakdown",
    "filterWarning": "Filter to replace",
    "lowBattery": "Low battery",
    "warningWaterMissing": "Water low",
    "warningBreakdown": "Breakdown",
    "warningFilter": "Filter to replace",
}

#: The fountains that send them, always through somebody else's Bluetooth.
FOUNTAIN_BLE = FOUNTAIN - FOUNTAIN_NEXT_GEN

ERROR_FLAGS: tuple[tuple[frozenset[str], dict[str, str]], ...] = (
    (FEEDER_CAMERA, FEEDER_CAMERA_ERROR_FLAGS),
    (FOUNTAIN_NEXT_GEN, FOUNTAIN_W7H_ERROR_FLAGS),
    (FOUNTAIN_BLE, BLE_FOUNTAIN_ALERT_FLAGS),
)


def error_flag_label(flag: str, device_type: str | None = None) -> str:
    """Human label for one `err{}` bit, or the raw flag name if none is known.

    Per device family, for the same reason NS1 is per category: nothing
    guarantees two models spell the same fault the same way, and a wrong label
    is worse than an untranslated one.
    """
    codename = (device_type or "").lower()
    for members, table in ERROR_FLAGS:
        if codename in members:
            return table.get(flag, flag)
    return flag


#: The one `err` flag that is no fault: the waste bin is full. It has its own
#: state key (`boxFull`), entity and notification, so it is kept out of
#: `errorMsg` and of the fault notifications, whichever way it arrives.
ERR_BIN_FULL = "full"


def error_flag_names(err: object) -> list[str]:
    """The flag names an `err` value raises, in the device's order.

    The field arrives in more than one shape: a bit object (a state report or a
    property post), one flag name or several joined by commas (an
    `error_start`), or a list of them. Names come back as the device spells
    them; `error_flag_label` translates one.
    """
    if isinstance(err, dict):
        return [str(k) for k, v in err.items() if v]
    if isinstance(err, (list, tuple)):
        return [str(v) for v in err if v]
    if err is None:
        return []
    return [part.strip() for part in str(err).split(",") if part.strip()]


@dataclass(frozen=True)
class FaultHelp:
    """What a fault means to somebody standing in front of the device.

    `cause` finishes the sentence "Error: ..." and is empty when nobody knows
    more than the flag's own name. `advice` is ours, not PetKit's: the ordinary
    thing to look at first, and never a claim about what broke.
    """
    cause: str = ""
    advice: str = ""


_RESTART = "Restart the device. If the fault comes back, unplug it for a minute."
_POWER = "Check the power adapter and its cable."
_REFILL = FaultHelp(advice="Refill the fountain.")
_PUMP = FaultHelp(advice="Unplug the fountain, clean the pump, then plug it back in.")
_FILTER = FaultHelp(advice="Replace the filter, then press Reset Filter.")

#: Which part a litter box's Hall sensors watch, only where somebody saw it. On
#: a Pura Max (t4) hallT is the side cover (a Pura Max 2, and
#: dwyschka/localkit#14) and hallB the waste bin (the same Pura Max 2). Nobody
#: confirmed hallL, nor these letters on another box, so those keep the sensor's
#: name and only say where to look.
_LITTER_PARTS = FaultHelp(
    advice="Check that every cover is closed and the waste bin is pushed all the way in.")

#: Family -> flag -> help, first match wins. Keyed like `ERROR_FLAGS`, for the
#: same reason: one letter does not name the same part on two models.
FAULT_HELP: tuple[tuple[frozenset[str], dict[str, FaultHelp]], ...] = (
    (frozenset({"t4"}), {
        "hallT": FaultHelp("the side cover is not closed", "Close the side cover."),
        "hallB": FaultHelp("the waste bin is not in place",
                           "Push the waste bin all the way in."),
        "hallL": _LITTER_PARTS,
    }),
    (LITTER, {"hallL": _LITTER_PARTS, "hallT": _LITTER_PARTS, "hallB": _LITTER_PARTS}),
    (FEEDER_CAMERA, {
        "DC": FaultHelp(advice=_POWER),
        "sys": FaultHelp(advice=_RESTART),
        "rtc_c": FaultHelp(advice=_RESTART),
        "moto": FaultHelp(
            advice="Unplug the feeder, check that no food is jammed, then plug it back in."),
        "blk_f": FaultHelp(advice="Look for food stuck in the outlet and remove it."),
        "blk_d": FaultHelp(advice="Look for food stuck in the outlet and remove it."),
        "camera": FaultHelp(advice=_RESTART),
        "serial": FaultHelp(advice=_RESTART),
    }),
    (FOUNTAIN_NEXT_GEN, {
        "DC": FaultHelp(advice=_POWER),
        "mcu": FaultHelp(advice=_RESTART),
        "rtc": FaultHelp(advice=_RESTART),
        "cameraL": FaultHelp(advice=_RESTART),
        "cameraE": FaultHelp(advice=_RESTART),
        "taryL": FaultHelp(advice="Put the drinking tray back in place."),
        "taryO": FaultHelp(advice="Put the drinking tray back in place."),
        "tankCU": FaultHelp(advice="Put the clean water tank back in place."),
        "tankDU": FaultHelp(advice="Put the waste tank back in place."),
        "tankCL": FaultHelp(advice="Fill the clean water tank."),
        "tankDF": FaultHelp(advice="Empty the waste tank."),
        # The one fault only a command clears: see `cycM` in the table above.
        "cycM": FaultHelp(advice="Press Reset Circulation Pump."),
    }),
    (FOUNTAIN_BLE, {
        "lackWarning": _REFILL, "warningWaterMissing": _REFILL,
        "breakdownWarning": _PUMP, "warningBreakdown": _PUMP,
        "filterWarning": _FILTER, "warningFilter": _FILTER,
        "lowBattery": FaultHelp(advice="Plug the fountain in to charge it."),
    }),
)


def fault_help(flag: str, device_type: str | None = None) -> FaultHelp:
    """What `flag` means on this model and what to try; empty when unknown."""
    codename = (device_type or "").lower()
    for members, table in FAULT_HELP:
        if codename in members:
            return table.get(flag, FaultHelp())
    return FaultHelp()


# --- NS8: BLE accessory opcodes -------------------------------------------
# The `cmd` of a frame between a fountain and the parent relaying it: the MQTT
# `cmd` beside `thing/service/ble`'s data and `ble_response`'s payload, and the
# opcode byte inside the `FA FC FD` frame (`devices/ble/framing.py`) -- the
# SAME number both ways, 220 is 0xDC. One numbering for every EverSweet; only
# the DATA block inside a frame differs per family (`w5.py`, `ctw3.py`).
#
# Not an event namespace and not to be merged with one: 210 here is a fountain
# opcode, and nothing stops a future firmware from sending `event_type=210`.
#
# The sources are not firmware RE of the parents: a parent forwards these bytes
# without interpreting them, so what each one means comes from the accessory's
# side -- mr-ransel's W5 protocol notes, aavdberg/ha-petkit's direct GATT
# client, PetKit's app (13.8.1) -- and from what came back over our relay.

#: Who sends a frame with this opcode.
BLE_TO_ACCESSORY = "to_accessory"
BLE_FROM_ACCESSORY = "from_accessory"
#: A request we send and the reply that comes back on the same opcode.
BLE_BOTH_WAYS = "both"

#: What `devices/ble/framing.py` may build a frame for. A read carries an empty
#: payload; a write restates a whole block. Anything else is refused there
#: rather than sent as a frame whose payload we would be inventing.
BLE_SEND_READ = "read"
BLE_SEND_WRITE = "write"


@dataclass(frozen=True)
class BleOpcode:
    """One BLE accessory opcode, graded like every other row in this module.

    Attributes:
        name: Short identifier, used in logs.
        label: Human label.
        direction: One of `BLE_TO_ACCESSORY`, `BLE_FROM_ACCESSORY`,
            `BLE_BOTH_WAYS`.
        grade: Evidence grade, from `GRADES`.
        send: `BLE_SEND_READ`, `BLE_SEND_WRITE`, or "" for an opcode we never
            send.
        source: Where the meaning comes from, verbatim.
        note: Caveat, or what is still unknown.
    """

    name: str
    label: str
    direction: str
    grade: str
    send: str = ""
    source: str = ""
    note: str = ""


BLE_OPCODES: dict[int, BleOpcode] = {
    # -- the direct-link session's opening. PetKit's app sends these over its
    # OWN GATT link before it asks a CTW3 for anything else, and a parent's
    # relay passes neither (#140: 84 and 86 went unanswered through a T4,
    # 2026-11-21, where 210/211/215/216 came back). So `send`, which is about
    # the relay, stays empty on them. The phone app runs them (#141), and the
    # app API hands it what 86 needs (`GET /app/v1/accessories/{id}/ble-sync`);
    # the server runs them over its own adapter (`devices/ble/session.py`).
    # A CTW3 on firmware 1.111 answered 213, 86, 200, 210, 211 and 212 to a
    # Linux host's adapter on 2026-12-30.
    84: BleOpcode(
        name="sync_time", label="Set clock", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="PetKit app 13.8.1: BaseDataConvertor.securityCheckAndSyncData "
               "@0x0035-0x00a5; reply PetkitBleClient.onReceiveCustomData "
               "@0x027e-0x029c",
        note="Six bytes: `00`, the seconds since 2000-01-01 UTC as a "
             "big-endian u32 ((now_ms - 946684800000) / 1000 -- shifted to "
             "local time only for an AQ device, and `CTW3BleClient.isAqDevice` "
             "is false), then the zone as whole hours + 12. A reply whose byte "
             "0 is not 1 is a failure. The epoch is why a record's `workTime` "
             "counts from 2000 (`devices/ble/ctw3.py::CTW3_CLOCK_EPOCH`). Silent "
             "through a T4's relay (#140); sent over a direct link only."),
    86: BleOpcode(
        name="security_check", label="Security check", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="PetKit app 13.8.1: BaseDataConvertor.securityCheckAndSyncData "
               "@0x0092-0x009e (also BaseDataConvertor.securityCheck); reply "
               "PetkitBleClient.onReceiveCustomData @0x025b-0x0279",
        note="The accessory's pairing `secret`, hex-decoded "
             "(ByteUtil.hexStrToByteArray) and left-padded with zeros to "
             "`BLE_SECRET_LEN` bytes (makeUpBtyesForward(bytes, 8)) -- the form "
             "`devices/ble/ctw3.py::ctw3_secret_hex` hands the phone app. A reply "
             "whose byte 0 is not 1 is a failure. The secret is the one "
             "`dev_ble_device` hands the parent, held in `ble_devices.json`. "
             "Silent through a T4's relay (#140); sent over a direct link only."),
    200: BleOpcode(
        name="get_version", label="Get firmware version", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="aavdberg/ha-petkit ble_client.py and slespersen/PetkitW5BLEMQTT "
               "parsers.py (both direct GATT), which agree; the app's session "
               "sends it between the 84 and the 201 (#140)",
        note="An empty request. The reply: byte 0 the hardware revision, byte 1 "
             "the firmware, shown as \"1.111\" (`BLEDevice.firmware`). Sent over a "
             "direct link only; the phone app uploads the pair with the drinks "
             "(#232)."),
    210: BleOpcode(
        name="get_state", label="Get state", direction=BLE_BOTH_WAYS,
        grade=INFERRED, send=BLE_SEND_READ,
        source="mr-ransel W5 protocol notes; aavdberg/ha-petkit (direct GATT)",
        note="An empty request answered with the status block: 12-18 bytes on "
             "the W5 family, 30 on a CTW3 (26 on older firmware) -- the long "
             "230's first 30 bytes without the config tail. Never yet seen "
             "answered over a parent's relay: until 2026-11 nothing here sent "
             "it, on the strength of a D4SH whose CTW3 pushed its status "
             "unasked."),
    211: BleOpcode(
        name="get_config", label="Get settings", direction=BLE_BOTH_WAYS,
        grade=CONFIRMED, send=BLE_SEND_READ,
        source="mr-ransel W5 protocol notes; a live CTW3 over the relay",
        note="The reply is the settings block a 221 writes: 12 bytes on a "
             "CTW3 (`03 03 00 78 04 b0 01 03 00 00 01 00` off a live one), "
             "13-14 on the W5 family. A CTW3 is silent to it over direct GATT "
             "on firmware 111, which is why aavdberg/ha-petkit never asks."),
    212: BleOpcode(
        name="sync_history", label="Sync drink history", direction=BLE_BOTH_WAYS,
        grade=INFERRED, send=BLE_SEND_READ,
        source="PetKit app 13.8.1: CTW3DataConvertor.startSyncHistoryRecord "
               "@0x0007 (PetkitBleMsg(212, new byte[0])); reply read by "
               "CTW3BleClient.onReceiveCustomData @0x0054-0x006c",
        note="CTW3 only (the W5 family's convertor has no such command). An "
             "empty request: nothing in it says where to resume, so what is "
             "sent back is the fountain's choice. The reply's DATA bytes 1-4 "
             "are a big-endian count of history BYTES waiting "
             "(ByteUtil.bytes2Int -> PetkitBleClient.maxDataLength); byte 0 "
             "is never read. Over a parent's relay PetKit's app sends this "
             "one frame and nothing after it (CTW3BleApiUtils.bleControlDevice "
             "@0x0027-0x009a posts getBleMsgList().get(0) to ble/controlDevice), "
             "so that is all we send too. Never yet seen answered."),
    213: BleOpcode(
        name="get_device_id", label="Get device id", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="PetKit app 13.8.1 (the session's first command); "
               "sakirsek/petkit-eversweet-ble-gateway docs/protocol.md",
        note="An empty request, the one answered before the 86. The reply is the "
             "accessory's id and serial, which nothing here reads: it is sent "
             "to wake the fountain. Direct link only."),
    215: BleOpcode(
        name="get_light_schedule", label="Get light schedule",
        direction=BLE_BOTH_WAYS, grade=INFERRED, send=BLE_SEND_READ,
        source="PetKit app 13.8.1: CTW3DataConvertor.getCTW3NewSetting @0x0007 "
               "(PetkitBleMsg(215, new byte[0])); reply parsed by "
               "CTW3DataConvertor.parseBleMsgData @0x00a6-0x0111; answered "
               "through a T4's relay (#140, PR #142, 2026-11-21)",
        note="CTW3 only. An empty request. The reply: byte 0 the schedule "
             "switch (the app stores 1 for 1 and 2 for anything else, "
             "`CTW3Settings.setLightConfig`), byte 1 the number of windows, "
             "then window i's start and end as big-endian minutes of the day "
             "at bytes 6+5i and 8+5i. The shape is confirmed by the one reply "
             "captured, `00 01 00 00 00 00 00 00 05 a0 ff` (off, 00:00-24:00); "
             "what bytes 2-5 hold and why the stride is 5 is not known. Read "
             "only: nothing here writes it."),
    216: BleOpcode(
        name="get_dnd_schedule", label="Get do-not-disturb schedule",
        direction=BLE_BOTH_WAYS, grade=INFERRED, send=BLE_SEND_READ,
        source="PetKit app 13.8.1: CTW3DataConvertor.getCTW3NewSetting @0x000e "
               "(PetkitBleMsg(216, new byte[0])); reply parsed by "
               "CTW3DataConvertor.parseBleMsgData @0x0039-0x00a4; answered "
               "through a T4's relay (#140, PR #142, 2026-11-21)",
        note="CTW3 only. The 215 layout, stored as `setDisturbConfig` / "
             "`setDisturbMultiTime`. The one reply captured, "
             "`00 01 00 00 00 00 05 28 01 68 ff`, is off with 22:00-06:00: a "
             "window may run past midnight. Read only."),
    220: BleOpcode(
        name="set_mode", label="Set power / mode", direction=BLE_TO_ACCESSORY,
        grade=INFERRED, send=BLE_SEND_WRITE,
        source="aavdberg/ha-petkit; PetKit app CTW3HomePresenter.changeDeviceMode",
        note="Answered with a bare `01` on the same cmd. A CTW3 adds a suspend "
             "byte the W5 family does not have: `[power, suspend, mode]`, and "
             "PetKit's Pause button restates the current mode, 3 on battery, "
             "with suspend flipped (`changePauseState`). See `CTW3_MODES`. "
             "The W5 family's is `[power, mode]` (mode 1 normal, 2 smart), "
             "not the `[mode, 0]` once sent here, which a W5 acked and "
             "ignored: field-verified by a third party on an EverSweet 3 Pro "
             "behind a D4SH (alex-so-3/petkit-local#60), not by us. The ack "
             "proves nothing -- any well-framed 220 gets `01` -- and a frame "
             "sent before the parent's `ble_relay_over(result 0)` is lost."),
    221: BleOpcode(
        name="set_config", label="Write settings", direction=BLE_TO_ACCESSORY,
        grade=INFERRED, send=BLE_SEND_WRITE,
        source="PetKit app CTW3DataConvertor.changeSmartMode / changeBatteryMode",
        note="The whole settings block, restated. The one 221 in the "
             "2026-08-11 capture hit a session that died (result 6) and did "
             "not take, so no write is proven applied over the relay."),
    222: BleOpcode(
        name="reset_filter", label="Reset filter", direction=BLE_TO_ACCESSORY,
        grade=INFERRED, send=BLE_SEND_WRITE,
        source="mr-ransel W5 protocol notes; PetKit app getCTW3ResetFilterElement",
        note="Empty payload. aavdberg/ha-petkit sends one zero byte instead."),
    230: BleOpcode(
        name="device_status", label="Status", direction=BLE_FROM_ACCESSORY,
        grade=CONFIRMED,
        source="issue #4 (a real CTW3 frame); mr-ransel W5 protocol notes",
        note="The status the accessory pushes: 42 bytes on a CTW3, the 30 of a "
             "210 plus the 12-byte settings block."),
    # -- the history stream. Everything below a 212 reply, as PetKit's app
    # runs it over a DIRECT link (`PetkitBleClient.onReceiveCustomData`,
    # `BaseDataConvertor`, app 13.8.1). None of it is sent through a RELAY: the
    # stream setting carries the GATT MTU of a link we are not party to, and
    # both acknowledgements echo a sequence byte a relayed frame has never
    # been seen to carry (the parent strips the header -- see 252). Over the
    # server's own link all of it is ours to say (`devices/ble/session.py`).
    67: BleOpcode(
        name="stream_check", label="History check", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="PetKit app 13.8.1: PetkitBleClient.onReceiveCustomData "
               "@0x03df-0x04a2; BaseDataConvertor.checkStreamData @0x0000-0x0049",
        note="The accessory asks (type 1) which packets of a batch arrived. "
             "The app answers cmd 67, type 2, the same sequence byte, with a "
             "4-byte big-endian bitmap: bit 31-i set for each packet index i "
             "(0-31) it holds. A batch with none missing below its "
             "`totalNumber` is parsed then; otherwise the bitmap asks for the "
             "rest. The accessory sends one `CTW3_HISTORY_CHUNK_BYTES` chunk and "
             "repeats this every 3 s until answered (sakirsek/petkit-eversweet-"
             "ble-gateway, measured). Answered over a direct link only."),
    68: BleOpcode(
        name="stream_data", label="History data", direction=BLE_FROM_ACCESSORY,
        grade=INFERRED,
        source="PetKit app 13.8.1: PetkitBleClient.onReceiveCustomData "
               "@0x030d-0x0327; PetkitBleMsg.<init>([B) @0x007b-0x00b7; "
               "CTW3DataConvertor.parseWorkData @0x0006-0x002c",
        note="Type 3, in the STREAM header `FA FC FE | cmd | type | index | "
             "total | len_lo | len_hi | data` (no sequence byte). Its data is "
             "whole 6-byte drink records, parsed per packet "
             "(`devices/ble/ctw3.py`)."),
    69: BleOpcode(
        name="stream_end", label="History end", direction=BLE_BOTH_WAYS,
        grade=INFERRED,
        source="PetKit app 13.8.1: PetkitBleClient.onReceiveCustomData "
               "@0x03c5-0x03cd; BaseDataConvertor.getStreamEndResponse @0x0008; "
               "CTW3BleClient.onReceiveCustomData @0x01f6",
        note="The accessory (type 1) says the stream is over; the app answers "
             "cmd 69, type 2, empty, same sequence byte, then logs \"ctw3 work "
             "sync data end\" and uploads the records (ctw3/saveWorkRecord). "
             "That answer is what empties the fountain's history: with none sent "
             "the 212 count does not move, and after the app's it is 0 "
             "(sakirsek/petkit-eversweet-ble-gateway, measured). Answered over a "
             "direct link only, and only for a history too long to be left."),
    80: BleOpcode(
        name="stream_setting", label="History stream setting",
        direction=BLE_BOTH_WAYS, grade=INFERRED,
        source="PetKit app 13.8.1: BaseDataConvertor.setStreamSetting "
               "@0x0000-0x001b, sent by CTW3BleClient.onReceiveCustomData "
               "@0x0070; reply PetkitBleClient.onReceiveCustomData @0x02a1",
        note="What starts the stream after a 212 reply: two 4-byte big-endian "
             "ints, packets per batch (32) and `maxPackageLength`, which is "
             "the phone's negotiated GATT MTU (PetkitBleClient."
             "onMtuChangeResult). A reply with data[0] == 1 is \"sync data "
             "start\". NOT sent through a relay: the MTU between a parent and "
             "its accessory is not ours to know, and inventing it is the guess "
             "this table exists to refuse. Over the server's own link it is."),
    82: BleOpcode(
        name="stream_data_82", label="History data (82)",
        direction=BLE_FROM_ACCESSORY, grade=INFERRED,
        source="PetKit app 13.8.1: PetkitBleClient.onReceiveCustomData @0x0315",
        note="Stored exactly as a 68 is, by the same branch; what tells the "
             "two apart is unknown (a resend is a plausible reading, not a "
             "sourced one). Decoded as 68."),
    251: BleOpcode(
        name="link_notice_251", label="Unknown (seen on link-up)",
        direction=BLE_FROM_ACCESSORY, grade=INFERRED,
        source="a CTW3 behind a D4SH (@strxno)",
        note="A short frame right after a session opens, before the CTW3's "
             "own run-info pass. Meaning unknown; its place in the exchange "
             "is all that is known."),
    252: BleOpcode(
        name="link_notice_252", label="Unknown (seen on link-up)",
        direction=BLE_FROM_ACCESSORY, grade=INFERRED,
        source="a CTW3 (type 24) behind a T4 Pura Max, firmware 1.652, 2026-11-17",
        note="`00 01`, unframed, ~0.3 s after `ble_relay_over` reports the "
             "link up (`action 1, result 0`), sharing its `event_id` -- and "
             "then nothing, on 4 of 4 link-ups, until the parent hangs up "
             "100-130 s later. Meaning unknown. Also seen from a D4SH."),
}

#: What is asked of a fountain each time its parent reports the BLE link up:
#: its status, then its settings -- both reads, empty payloads, and once per
#: link-up.
#:
#: INFERRED, and the evidence is what NOT asking produced. A T4 (1.652) relaying
#: a CTW3 brought the link up on 4 of 4 sessions and passed on nothing but one
#: 252, where a D4SH's CTW3 had pushed its run-info unasked (the observation
#: everything before this relied on). Whether the CTW3 answers a 210 sent over
#: a T4's relay is exactly what has not been seen yet; a 211 has been answered
#: over a relay before.
BLE_LINK_UP_READS: tuple[int, ...] = (210, 211)
BLE_LINK_UP_READS_GRADE = INFERRED

#: What a CTW3 is asked on top of `BLE_LINK_UP_READS`: its light and
#: do-not-disturb schedules, in the order PetKit's app asks them after 210 and
#: 211 (`CTW3DataConvertor.getCTW3NewSetting`). Both came back through a T4's
#: relay in the #140 experiment, which is what puts them here.
BLE_LINK_UP_EXTRA_READS: dict[str, tuple[int, ...]] = {"ctw3": (215, 216)}


def ble_link_up_reads(ble_type: str) -> tuple[int, ...]:
    """Every read sent to an accessory of this type when its link comes up."""
    return BLE_LINK_UP_READS + BLE_LINK_UP_EXTRA_READS.get(ble_type, ())

#: The accessory's own side of a link-up: a frame seen only right after the
#: link comes up. Read as a link-up in its own right, because it can arrive
#: without the parent's `ble_relay_over` ahead of it.
BLE_LINK_NOTICES = frozenset({251, 252})

#: What is asked of a CTW3 once its link-up reads are answered: its drink
#: history, one empty 212 per relay session (`mqtt/ble_relay.py` bounds it).
#:
#: INFERRED, and the order is PetKit's: its app asks 210, 211, 215, 216 and
#: only then 212 (`CTW3BleClient.onReceiveCustomData` @0x0116, after
#: `onConnectSuccess`), so a fountain that never answered the reads is never
#: asked for its history either. Only the request is sent -- see the stream
#: rows above for what is not, and why.
BLE_HISTORY_SYNC_CMD = 212
BLE_HISTORY_SYNC_TYPES = frozenset({"ctw3"})
BLE_HISTORY_SYNC_GRADE = INFERRED

#: The opcodes whose data is drink records: 68 and the 82 the app stores alike.
BLE_HISTORY_DATA = frozenset({68, 82})

#: What a direct session asks, in order, up to the size of the history
#: (`devices/ble/session.py`). PetKit's app asks more in between (201, 66, 211,
#: 215, 216): none of it is needed for the drinks, and the fountain closes a
#: link by itself after 28.7 s (sakirsek/petkit-eversweet-ble-gateway).
CTW3_SESSION_STEPS: tuple[int, ...] = (213, 86, 84, 200, 210, 212)
CTW3_SESSION_GRADE = INFERRED

#: Packets per batch, as the app's 80 states it.
CTW3_STREAM_BATCH = 32
#: The most history sent before a 67 has to be answered. MEASURED by
#: sakirsek/petkit-eversweet-ble-gateway on a CTW3: 85 records and no more,
#: which is the whole records a 512-byte chunk holds. A history longer than
#: this cannot be left on the fountain, or its oldest chunk hides the rest.
CTW3_HISTORY_CHUNK_BYTES = 510
CTW3_HISTORY_CHUNK_GRADE = INFERRED

#: PetKit's GATT service and its two characteristics (`PetkitBleParameter.
#: <clinit>`, app 13.8.1). What each characteristic can do is read off the
#: accessory: on a real CTW3 the two are not the way round the app names them.
BLE_GATT_SERVICE = "0000aaa0-0000-1000-8000-00805f9b34fb"
BLE_GATT_WRITE = "0000aaa1-0000-1000-8000-00805f9b34fb"
BLE_GATT_NOTIFY = "0000aaa2-0000-1000-8000-00805f9b34fb"

#: Bytes of the pairing secret a 86 carries, the stored hex left-padded with
#: zeros to this width. INFERRED, from the same app code as the 86 row.
BLE_SECRET_LEN = 8
BLE_SECRET_GRADE = INFERRED


def ble_opcode_label(cmd: object) -> str:
    """`cmd 252 (Unknown (seen on link-up))`-style text for a log line."""
    op = BLE_OPCODES.get(cmd) if isinstance(cmd, int) else None
    return f"cmd {cmd} ({op.label})" if op else f"cmd {cmd}"


@dataclass(frozen=True)
class FountainMode:
    """One value of a fountain's status `mode` byte, graded like an opcode.

    Attributes:
        key: The stable key: Home Assistant's select option, the app API's
            `display`. User state -- an automation matches on it.
        label: PetKit's own name for it, in its English UI.
        grade: Evidence grade, from `GRADES`.
        selectable: Whether a cmd-220 write may ask for it. A mode the
            fountain enters by itself is shown, never offered.
        source: Where the meaning comes from, verbatim.
        note: Caveat, or what is still unknown.
    """

    key: str
    label: str
    grade: str
    selectable: bool
    source: str = ""
    note: str = ""


#: A CTW3's status byte 2 (`devices/ble/ctw3.py`), and cmd 220's third byte.
#:
#: PetKit's app (13.8.1) draws four buttons for a CTW3 -- Pause, Continuous,
#: Intermittent, Battery mode -- and `CTW3HomeActivity.onClick` wires them so:
#: Continuous is `CTW3HomePresenter.changeDeviceMode(1)` and Intermittent
#: `changeDeviceMode(2)`, both skipped while `CTW3Record.getMode() == 3`; Battery
#: mode sends NO mode at all -- it opens `CTW3BatteryModeWindow` and writes the
#: battery working/sleep times with a cmd 221 (`changeBatteryModeTime` ->
#: `CTW3DataConvertor.changeBatteryMode`). So 3 is a mode the fountain reports
#: and the app can never select: the fountain's own, on battery.
#:
#: Anything else is not a mode and is not stored (the decoder drops it, and the
#: last real mode stands). 0 is the case that rule was written for: a CTW3 is
#: suspected of reporting it in the sleep half of its smart cycle
#: (aavdberg/ha-petkit issue #57, which asked for the frame and never got one).
#: That suspicion was once stretched to cover every value outside 1/2, 3
#: included; no capture here or there shows a smart cycle reporting 3 -- the one
#: real CTW3 status frame we hold (issue #4) reads 1.
CTW3_MODES: dict[int, FountainMode] = {
    1: FountainMode(
        key="normal", label="Continuous", grade=CONFIRMED, selectable=True,
        source="issue #4 (a real cmd-230 frame reads 1); PetKit app "
               "CTW3HomeActivity.onClick ll_persistent_icon -> changeDeviceMode(1)",
        note="The pump runs without a break."),
    2: FountainMode(
        key="smart", label="Intermittent", grade=INFERRED, selectable=True,
        source="PetKit app CTW3HomeActivity.onClick ll_induction_icon -> "
               "changeDeviceMode(2); aavdberg/ha-petkit (a production log)",
        note="Runs `smartWorkingTime`, rests `smartSleepTime` (minutes). "
             "`smart` is the key and stays: PetKit calls this Intermittent."),
    3: FountainMode(
        key="battery", label="Battery mode", grade=INFERRED, selectable=False,
        source="PetKit app CTW3HomeActivity.onClick (modes 1 and 2 skipped "
               "while getMode() == 3; ll_customize_icon sends no mode), "
               "CTW3HomePresenter.changeBatteryModeTime",
        note="Entered by the fountain itself, unplugged; runs `energyInterval`, "
             "rests `sleepTime` (seconds). Not yet seen on our side: unplugging "
             "one and reading its status would confirm it."),
}

#: The mode a CTW3 reports on battery, in which PetKit's app refuses to switch
#: it to another.
CTW3_BATTERY_MODE = 3

#: The battery working and sleep times, `(min, max)` in SECONDS, each a multiple
#: of its minimum. PetKit's two `CTW3BatteryModeWindow` constructors pass
#: `(15, 300, 60, 10800)` (`CTW3HomeActivity.initWindow`,
#: `CTW3PowerManagementActivity`), and its seek bars step by the minimum
#: (`progress * min + min`). Graded with the app, not with the fountain: what
#: the firmware does with a value outside them is unknown.
CTW3_BATTERY_WORK_RANGE = (15, 300)
CTW3_BATTERY_SLEEP_RANGE = (60, 10800)
CTW3_BATTERY_RANGES_GRADE = INFERRED


# --- NS9: rows built from an accessory's own history records -----------------
#
# A BLE fountain keeps its own log of visits and hands it over on request (the
# 212 exchange above). A record has a time and a length and nothing else -- no
# code, no event id, no pet -- so the `event_type` stored for it is OURS, and a
# separate namespace keeps it from passing for something a device sent. The
# `ble_` prefix cannot collide with an HTTP code (those are numeric) and no MQTT
# topic seen from any device uses it.

#: The name a CTW3 drink record is stored under.
BLE_DRINK_EVENT = "ble_drink"
#: A warning seen raised in a Bluetooth fountain's status, then seen gone.
BLE_ALERT_START = "ble_alert_start"
BLE_ALERT_OVER = "ble_alert_over"

BLE_RECORD_EVENTS: dict[str, EventCode] = {
    BLE_DRINK_EVENT: EventCode(
        kind=KIND_DRINKING, label="Drinking done", grade=INFERRED, anchor=True,
        role=ROLE_DONE, done_word="drinking", families=frozenset({"ctw3"}),
        firmware="PetKit app 13.8.1 CTW3DataConvertor.parseWorkData "
                 "(CTW3WorkData stayTime, workTime)",
        note="One 6-byte record of a CTW3's history stream: when, and for how "
             "many seconds. PetKit's app calls it a work record and uploads it "
             "verbatim (ctw3/saveWorkRecord), formatting stayTime as seconds "
             "(CTW3Utils.calcStayTimeStr) -- the cloud does the rest, so its "
             "meaning as a DRINK is the app's drink-record screen's, not a "
             "firmware's. Not yet seen from a real fountain. Timed from its "
             "own content (event_start/event_end), so no start row opens it."),
    BLE_ALERT_START: EventCode(
        kind=KIND_ERROR, label="Error", grade=INFERRED, anchor=True,
        role=ROLE_ERROR_START, families=FOUNTAIN_BLE,
        note="Ours: the fountain only shows a flag in its status. Its content's "
             "`err` is that flag's name (BLE_FOUNTAIN_ALERT_FLAGS), its time the "
             "reading that first carried it."),
    BLE_ALERT_OVER: EventCode(
        kind=KIND_ERROR, label="Error cleared", grade=INFERRED,
        role=ROLE_ERROR_OVER, families=FOUNTAIN_BLE,
        note="Ours, as BLE_ALERT_START: the first reading without the flag."),
}


# --- derived views ---------------------------------------------------------
# Computed once at import so hot paths do set membership rather than dataclass
# attribute walks. Only the four below have readers; a set nothing asks for is
# a table that can drift from `EventCode` without anything noticing, so derive
# a new one where it is needed rather than pre-computing it here.

def _codes_where(table: dict[str, EventCode], **match: object) -> frozenset[str]:
    """Keys of `table` whose `EventCode` matches every attribute in `match`."""
    return frozenset(
        key for key, code in table.items()
        if all(getattr(code, attr) == value for attr, value in match.items())
    )


#: Every key in either namespace, for the derived sets below and for callers
#: that only need "is this code a detail step?" rather than its meaning.
#:
#: MQTT names cannot collide with numeric codes, but HTTP codes DO collide
#: across categories, so the litter table wins here -- see
#: `DEFAULT_HTTP_CATEGORY`. Anything that needs a code's meaning must go
#: through `lookup(event_type, device_type)` instead of reading this.
ALL_EVENT_CODES: dict[str, EventCode] = {
    **BLE_RECORD_EVENTS,
    **MQTT_EVENT_TOPICS,
    **FEEDER_HTTP_CODES,
    **FOUNTAIN_HTTP_CODES,
    **LITTER_HTTP_CODES,
}

DETAIL_CODES = _codes_where(ALL_EVENT_CODES, detail=True)
ANCHOR_CODES = _codes_where(ALL_EVENT_CODES, anchor=True)
DONE_CODES = _codes_where(ALL_EVENT_CODES, role=ROLE_DONE)
#: Completion steps a user actually sees. A cycle emits several `role=DONE`
#: steps (a cleaning cycle closes with both a light cycle and the cleaning
#: itself), so "the completion" means the one that is not folded away as
#: detail -- it is the line that heads an unparented cycle's card and the one
#: that carries the episode's waste photos.
PRIMARY_DONE_CODES = DONE_CODES - _codes_where(ALL_EVENT_CODES, detail=True)


def lookup(event_type: str | None,
           device_type: str | None = None) -> EventCode | None:
    """The `EventCode` for a raw event_type, or None if we do not know it.

    Args:
        event_type: A numeric HTTP code as a string, or an MQTT topic name.
            The two cannot collide, so one call resolves either namespace.
        device_type: The reporting device's codename. **Supply it whenever you
            have one.** HTTP codes mean different things per category -- 2 is
            `feed_over` on a feeder and `err_over` on a litter box -- so
            omitting it falls back to `DEFAULT_HTTP_CATEGORY`, which is right
            for a litter box and wrong for a feeder.

    An unrecognised codename does NOT drop the event: it falls back to the
    default table, because labelling a device we have not classified is better
    than showing its owner a bare code.
    """
    if not event_type:
        return None
    key = str(event_type)
    if (device_type or "").lower() == "t4" and key == T4_LITTER_CALIBRATION_EVENT:
        return T4_LITTER_CALIBRATION_DONE

    category = category_of(device_type) or DEFAULT_HTTP_CATEGORY
    code = HTTP_CODES_BY_CATEGORY.get(category, {}).get(key)
    if code is not None:
        return code
    # A category with a sparse table (the feeder's, mostly unrecovered) still
    # gets MQTT names, which ARE global.
    code = MQTT_EVENT_TOPICS.get(key.lower())
    if code is not None:
        return code
    # Our own names for rows built from an accessory's history (NS9).
    return BLE_RECORD_EVENTS.get(key)


def is_transport(event_type: str | None, device_type: str | None = None) -> bool:
    """Whether a report is transport plumbing that is never stored as an event.

    The rule documented at `MQTT_TRANSPORT_TOPICS`, for either namespace.
    Per device category like `lookup`: HTTP 52 is a BLE relay report on a
    litter box or a feeder, and on a fountain, whose table does not have it,
    it is an unknown code and is kept, so it can still be noticed.
    """
    code = lookup(event_type, device_type)
    return code is not None and code.kind == KIND_SYSTEM


def codes_for(device_type: str | None) -> dict[str, EventCode]:
    """Every code a given device codename can emit, both namespaces.

    Used by the panel to describe what a device *could* report, and by the
    tests to assert the tables stay complete. Unlike `lookup`, this filters
    strictly by family -- it answers "what should I expect?", not "what is
    this?", and a wrong family guess must never cost a user their event.
    """
    if not device_type:
        return dict(ALL_EVENT_CODES)
    codename = device_type.lower()
    category = category_of(codename) or DEFAULT_HTTP_CATEGORY
    table = {**BLE_RECORD_EVENTS, **MQTT_EVENT_TOPICS,
             **HTTP_CODES_BY_CATEGORY.get(category, {})}
    if codename == "t4":
        table[T4_LITTER_CALIBRATION_EVENT] = T4_LITTER_CALIBRATION_DONE
    return {key: code for key, code in table.items()
            if codename in code.families}


def visit_summary_event_types(device_type: str | None) -> list[str]:
    """The raw event_types that mean "a completed toilet visit" on this model.

    Both namespaces, because a litter box reaches us over either transport: the
    HTTP code `10` and the MQTT topic `pet_out` are the same event. Derived from
    the tables rather than restated, so a code that gains or loses the
    visit-summary role cannot leave a hard-coded list behind — which is exactly
    how the SQL that counts visits and the runtime branch that accumulates them
    would drift into counting different things.
    """
    return sorted(key for key, code in codes_for(device_type).items()
                  if code.kind == KIND_TOILET and code.role == ROLE_VISIT_SUMMARY)


def is_feed_done(code: EventCode) -> bool:
    """Whether `code` is a finished feed: food left the hopper.

    `eat_over` shares the feeding kind and the done role -- it closes a cat's
    meal on the camera feeders -- so the kind and role alone would date Last
    Feed from somebody eating.
    """
    return (code.kind == KIND_FEEDING and code.role == ROLE_DONE
            and code.done_word == "feeding")


def pet_meal_event_types() -> list[str]:
    """The raw event_types that mean "a pet finished eating", on any feeder.

    Only camera feeders see one. Asked for every model at once, like a pet's
    visits: a pet is not tied to one feeder.
    """
    return sorted({key for family in FEEDER_CAMERA for key, code in codes_for(family).items()
                   if code.kind == KIND_FEEDING and code.role == ROLE_DONE
                   and code.done_word == "eating"})


def feed_done_event_types(device_type: str | None) -> list[str]:
    """The raw event_types that mean "a feed finished" on this model.

    Both namespaces, and derived from the tables, for the reason
    `visit_summary_event_types` gives: the SQL that rebuilds the day's feeds at
    startup and the runtime branch that keeps them must count the same thing.
    """
    return sorted(key for key, code in codes_for(device_type).items()
                  if is_feed_done(code))
