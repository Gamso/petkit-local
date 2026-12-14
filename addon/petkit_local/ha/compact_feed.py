"""A feeding schedule as ``07:00=10, 18:30=10``: short enough for an HA text entity.

Home Assistant caps an MQTT ``text`` entity at 255 characters and DISCARDS a
longer state, keeping whatever it showed before. A feeding plan as JSON passes
that at about four meals once ``itemJsonString`` is in it, so the
``Feeding Schedule`` entity went on showing an old plan -- and saving that stale
value back from HA overwrote the real one. Upstream alex-so-3/petkit-local#69
found it on a single-hopper D4; it is the same JSON, and the same cap, on a
Dual-Hopper.

So a plan that is ONE every-day group is published as ``HH:MM=amount`` pairs,
comma separated, and read back the same way. The amount is in the model's own
key, exactly as the panel's schedule editor stores it
(``ha/schedules.py::clean_meal_amounts``):

* a single-hopper feeder: ``07:00=10`` is ``a: 10``, the device's own unit (not
  portions -- the firmware divides it by ``factor``, 10 on a D4), and a bare
  ``07:00`` is ``NEW_SINGLE_MEAL``, the size the panel gives a new meal;
* a Dual-Hopper: ``07:00=1+2`` is ``a1: 1, a2: 2`` portions, ``07:00=1`` is
  ``1+0`` and a bare ``07:00`` is one portion from the first hopper.

``none`` is a plan with no meals. A plan with weekday groups cannot be said this
way and stays JSON, which is also still accepted on save. Anything else --
including an empty save -- is refused, so a blank field cannot wipe the plan.
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from petkit_local.utils.coerce import to_int
from petkit_local.utils.const import DEVICE_TYPES_FEEDER_DUAL

if TYPE_CHECKING:
    from petkit_local.devices.base import Device

EVERY_DAY = "1,2,3,4,5,6,7"
NO_MEALS = "none"
#: Every amount is a single byte on the device (`clean_meal_amounts`).
MAX_AMOUNT = 255
#: A bare ``HH:MM`` on a single hopper: the `a` the panel gives a new meal
#: (`schedules.js::SINGLE_MEAL_AMOUNT`), which is `ha/commands.py::
#: SINGLE_HOPPER_AMOUNT` -- not imported, as `ha/commands.py` imports this.
NEW_SINGLE_MEAL = 10

_MEAL_RE = re.compile(r"(\d{1,2}):(\d{2})(?:=(\d{1,3})(?:\+(\d{1,3}))?)?")


def looks_like_json(text: str) -> bool:
    """Whether a save is the JSON form rather than the compact one."""
    return str(text or "").lstrip().startswith("{")


def _amount_text(meal: dict[str, Any], dual: bool) -> str | None:
    if dual:
        first, second = to_int(meal.get("a1"), 0), to_int(meal.get("a2"), 0)
        if first is None or second is None:
            return None
        return f"{first}+{second}"
    amount = to_int(meal.get("a", meal.get("a1")), None)
    return None if amount is None else str(amount)


def format_compact_feed(feed: Any, dual: bool) -> str | None:
    """The plan as ``HH:MM=amount, ...``; None when it cannot be said that way.

    Groups without meals are ignored (a new plan holds one), so a plan with no
    meals at all is ``none``. More than one group with meals, or one that does
    not repeat every day, is None: the caller publishes JSON instead.
    """
    groups = feed.get("schedule") if isinstance(feed, dict) else None
    groups = [g for g in groups or [] if isinstance(g, dict) and g.get("it")]
    if not groups:
        return NO_MEALS
    if len(groups) != 1:
        return None
    days = sorted(str(groups[0].get("re", "")).replace(" ", "").split(","))
    if days != EVERY_DAY.split(","):
        return None
    parts = []
    for meal in sorted(groups[0]["it"], key=lambda m: to_int(m.get("t"), 0) or 0):
        if not isinstance(meal, dict):
            return None
        second_of_day = to_int(meal.get("t"), None)
        amount = _amount_text(meal, dual)
        if second_of_day is None or not 0 <= second_of_day < 86400 or amount is None:
            return None
        parts.append(f"{second_of_day // 3600:02d}:{second_of_day % 3600 // 60:02d}={amount}")
    return ", ".join(parts)


def parse_compact_feed(text: str, dual: bool) -> list[dict[str, Any]] | None:
    """The meals of ``HH:MM=amount, ...`` as ONE every-day group, or None.

    Returns the plan's ``schedule`` list only: the caller keeps everything else
    the stored plan holds (its one-off feeds above all). Two meals at the same
    minute keep the later one. None for anything malformed or empty, and for a
    meal that would dispense nothing.
    """
    text = str(text or "").strip()
    if not text:
        return None
    meals: dict[int, dict[str, int]] = {}
    if text.lower() != NO_MEALS:
        for token in re.split(r"[,;\s]+", text):
            if not token:
                continue
            match = _MEAL_RE.fullmatch(token)
            if not match:
                return None
            hour, minute = int(match.group(1)), int(match.group(2))
            first, second = match.group(3), match.group(4)
            if hour > 23 or minute > 59:
                return None
            if dual:
                amounts = {"a1": int(first) if first else 1,
                           "a2": int(second) if second else 0}
            elif second is not None:
                return None  # a single hopper has no second amount
            else:
                amounts = {"a": int(first) if first else NEW_SINGLE_MEAL}
            values = list(amounts.values())
            if any(v > MAX_AMOUNT for v in values) or not any(values):
                return None
            meals[hour * 3600 + minute * 60] = amounts
    items = [{"id": f"n_{t}", "t": t, **amounts} for t, amounts in sorted(meals.items())]
    return [{"re": EVERY_DAY, "it": items}]


def is_dual(device: Device) -> bool:
    """Whether this feeder's meals carry `a1`/`a2` (`ha/schedules.is_dual_hopper`)."""
    return device.device_type.lower() in DEVICE_TYPES_FEEDER_DUAL


def feed_schedule_text(device: Device) -> str:
    """The ``Feeding Schedule`` text entity's value: compact, or JSON if it must be."""
    feed = device.config.get("feed_schedule", {})
    compact = format_compact_feed(feed, is_dual(device))
    return compact if compact is not None else json.dumps(feed)
