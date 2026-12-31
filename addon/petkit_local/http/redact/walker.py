"""Where the rules run: the recursive descent over one decoded body.

Every rule in `rules.py` matches on the SHAPE of an object, so something has to
carry them to every object there is — including the ones hidden inside a JSON
document that arrived encoded as a string, which is how the heartbeat carries
its commands. That is all this module does; it decides nothing about content.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from petkit_local.http.redact import _DROP, RedactionPolicy, RedactionResult
from petkit_local.http.redact.rules import (
    _match_cvr_capacity, _match_faces, _match_locale, _match_mqtt, _match_oss_sts, _match_ota_shape,
    _match_rce, _match_secret,
    _match_server, canonical_keys,
)

log = logging.getLogger(__name__)

#: What cJSON skips before a value: a BOM, and every character up to a space.
_CJSON_BLANK = "\ufeff" + "".join(map(chr, range(33)))


# --- the walker -------------------------------------------------------------


def _walk(node: Any, path: str, policy: RedactionPolicy,
          out: RedactionResult, *, in_list: bool) -> Any:
    """Rewrite one node, returning its replacement or `_DROP`.

    `in_list` is what makes a hostile heartbeat entry disappear whole. A dropped
    value inside a plain object just loses that key, but inside a list element
    the element itself goes — which is the shape the firmware iterates over in
    `result[]`, where a stripped-but-present entry would still be a command.
    """
    if isinstance(node, dict):
        return _walk_dict(node, path, policy, out, in_list=in_list)
    if isinstance(node, list):
        cleaned = []
        for i, item in enumerate(node):
            got = _walk(item, f"{path}[{i}]", policy, out, in_list=True)
            if got is not _DROP:
                cleaned.append(got)
        return cleaned
    if isinstance(node, str):
        return _walk_json_string(node, path, policy, out)
    return node


def _walk_dict(node: dict, path: str, policy: RedactionPolicy,
               out: RedactionResult, *, in_list: bool) -> Any:
    """Apply every rule to one object, then descend into what is left."""
    if _match_rce(node, path, policy, out):
        return _DROP
    if _match_ota_shape(node, path, policy, out):
        return _DROP

    node = _match_server(node, path, policy, out)
    node = _match_mqtt(node, path, policy, out)
    node = _match_oss_sts(node, path, policy, out)
    node = _match_cvr_capacity(node, path, policy, out)
    node = _match_secret(node, path, policy, out)
    node = _match_locale(node, path, policy, out)
    node = _match_faces(node, path, policy, out)

    cleaned: dict[str, Any] = {}
    tainted = False
    for key, value in node.items():
        got = _walk(value, f"{path}.{key}" if path else str(key), policy, out, in_list=False)
        if got is _DROP:
            tainted = True
            continue
        cleaned[key] = got

    # A list element that lost a child loses itself: `{"time": .., "content":
    # "<the command>"}` must not survive as a bare timestamp.
    if tainted and in_list:
        return _DROP
    return cleaned


def _load_as_cjson(text: str) -> tuple[Any, bool] | None:
    """Decode an encoded document as the firmware's cJSON would.

    Returns `(value, exact)`, or None when it cannot be read. Python refuses
    text after the value and raw control characters, and keeps the LAST of two
    equal keys; cJSON stops at the end of the value, takes the characters, and
    finds the FIRST. Either difference let a command through unseen. `exact` is
    False when the text itself must not be forwarded because of one.
    """
    repeated = False

    def first_wins(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal repeated
        found: dict[str, Any] = {}
        for key, value in pairs:
            repeated = repeated or key in found
            found.setdefault(key, value)
        return found

    try:
        value = json.loads(text, object_pairs_hook=first_wins)
        return value, not repeated
    except ValueError:
        pass
    try:
        value, _end = json.JSONDecoder(
            object_pairs_hook=first_wins, strict=False).raw_decode(text.lstrip(_CJSON_BLANK))
        return value, False
    except ValueError:
        return None


def _walk_json_string(node: str, path: str, policy: RedactionPolicy,
                      out: RedactionResult) -> Any:
    """Descend into a JSON object/array that arrived encoded as a string.

    This is how the heartbeat delivers commands (`handlers/heartbeat.py`), so it
    is the single most important case in the walker. Only `{`/`[` bodies are
    considered, so a numeric or quoted string is never silently retyped, and the
    string is re-encoded only when something actually changed, or when the
    device could read it otherwise than we did (`_load_as_cjson`).

    An object nobody here can read is withheld, as an unreadable body is
    (`RedactionResult.unreadable`): the device may still make a command of it.
    """
    first = node.lstrip(_CJSON_BLANK)[:1]
    if first not in ("{", "["):
        return node
    loaded = _load_as_cjson(node)
    if loaded is None:
        if first == "[":
            return node  # text such as "[info] ...": a command is an object
        log.warning("Withheld an unreadable encoded object from upstream at %s", path)
        return _DROP
    inner, exact = loaded

    got = _walk(canonical_keys(inner), path, policy, out, in_list=False)
    if got is _DROP:
        return _DROP
    if got == inner and exact:
        return node
    # Compact: a nested JSON string re-encoded here rides inside a device-facing
    # MQTT frame, whose parser is whitespace-strict (`mqtt/bridge.py::_dumps`).
    # Harmless on the HTTP path, which tolerates whitespace and only reaches
    # this re-encode when a value actually changed.
    return json.dumps(got, separators=(",", ":"))
