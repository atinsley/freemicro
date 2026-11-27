"""The settings submenus: what the menu offers, and what each choice writes.

Pure, like :mod:`freemicro.menubar.model`: a keymap *document* (the raw JSON,
comments and all) goes in, :class:`~freemicro.menubar.model.MenuItem` trees
come out. Every choice carries its effect as data - a tuple of
``(path, value)`` writes - so the Cocoa layer has exactly one thing to do with a
click: hand the writes to :func:`apply_writes`.

Why writes and not "set ENC_CW to scroll up": one menu choice often means
several leaves. "Clockwise scrolls up" is *two* bindings; "Brightness 50%" is
one leaf per lighting state. Keeping the effect a list of leaves is what lets
:func:`apply_writes` merge them onto whatever the file says now, through the
same ``configio.save_document`` the web editor uses - so the menu can never
write something the editor would refuse, and never rewrites a binding it did
not mean to touch.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from freemicro.menubar.model import MenuItem

Path_ = tuple[str, ...]
Write = tuple[Path_, Any]


class _Delete:
    """Sentinel value: remove this leaf (a profile override going back to default)."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<delete>"


DELETE = _Delete()

#: The action string every settings choice dispatches through.
APPLY = "apply_setting"

#: Inputs offered under Keys, in the order they sit on the pad. ACT11 is the
#: silent second half of the wide MIC cap and the dial's turn directions are
#: covered by the Dial menu, so neither is listed here.
KEY_INPUTS: tuple[str, ...] = (
    "AG00", "AG01", "AG02", "AG03", "AG04", "AG05",
    "ACT06", "ACT07", "ACT08", "ACT09", "ACT10", "ACT12",
    "ENC_CLK",
    "JOY_UP", "JOY_DOWN", "JOY_LEFT", "JOY_RIGHT",
)

_FIXED_NAMES = {
    "ENC_CLK": "Dial press",
    "JOY_UP": "Stick up",
    "JOY_DOWN": "Stick down",
    "JOY_LEFT": "Stick left",
    "JOY_RIGHT": "Stick right",
}

#: Bindings never offered as presets for other keys: the dial's turns are
#: managed whole by the Dial menu, and ACT11 is the silent half of MIC.
_NOT_HARVESTED = ("ENC_CW", "ENC_CC", "ACT11")

#: Ignored when comparing two bindings: they describe, they do not act.
_DESCRIPTIVE = ("label", "comment", "_comment")

_SWITCH_CHROME_CLAUDE = (
    'case "$(lsappinfo info -only bundleID "$(lsappinfo front)")" in '
    "*com.anthropic.claudefordesktop*) open -b com.google.Chrome;; "
    "*) open -b com.anthropic.claudefordesktop;; esac"
)

#: Actions worth offering on any key. Each must validate on every input; the
#: test suite parses all of them through the real config parser.
PRESETS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("Focus this key's agent", {"action": "focus_session"}),
    ("Open this key's chat (Claude app)", {
        "action": "focus_session", "new_chat": True, "otherwise": "cmd+shift+]",
    }),
    ("Approve newest prompt (hold = always)", {
        "action": "answer_permission", "answer": "approve",
        "long_press": "always", "otherwise": "cmd+return",
    }),
    ("Decline newest prompt", {
        "action": "answer_permission", "answer": "reject", "otherwise": "escape",
    }),
    ("Return", {"action": "key", "key": "return"}),
    ("Escape", {"action": "key", "key": "escape"}),
    ("Cmd+Return", {"action": "key", "key": "cmd+return"}),
    ("Shift+Tab (cycle permission mode)", {"action": "key", "key": "shift-tab"}),
    ("New Claude chat", {"action": "shell", "command": "open 'claude://code/new'"}),
    ("Archive this chat", {
        "action": "sequence",
        "steps": [
            {"key": "cmd+k"}, {"wait": 0.3}, {"text": "archive"},
            {"wait": 0.4}, {"key": "return"},
        ],
    }),
    ("Previous chat / tab", {"action": "key", "key": "cmd+shift+["}),
    ("Next chat / tab", {"action": "key", "key": "cmd+shift+]"}),
    ("Switch between Chrome and Claude", {
        "action": "shell", "command": _SWITCH_CHROME_CLAUDE,
    }),
    ("Type /fork", {"action": "text", "text": "/fork"}),
    ("Do nothing", {"action": "none"}),
)

SCROLL_SPEEDS: tuple[tuple[str, int], ...] = (("Slow", 30), ("Normal", 60), ("Fast", 120))
BRIGHTNESS_STEPS: tuple[int, ...] = (25, 50, 75, 100)


# ---------------------------------------------------------------------------
# Reading the document
# ---------------------------------------------------------------------------

def read_at(document: Mapping[str, Any], path: Sequence[str]) -> Any:
    node: Any = document
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _section(document: Mapping[str, Any], name: str) -> dict[str, Any]:
    value = document.get(name)
    return value if isinstance(value, dict) else {}


def signature(binding: Any) -> str:
    """What a binding *does*, ignoring how it is described."""
    if not isinstance(binding, dict):
        return json.dumps(binding, sort_keys=True)
    acting = {k: v for k, v in binding.items() if k not in _DESCRIPTIVE}
    return json.dumps(acting, sort_keys=True)


def input_name(input_id: str, document: Mapping[str, Any]) -> str:
    """"Agent 1", "FAST", "Dial press" - what the key is called on the pad."""
    if input_id in _FIXED_NAMES:
        return _FIXED_NAMES[input_id]
    if input_id.startswith("AG") and input_id[2:].isdigit():
        return f"Agent {int(input_id[2:]) + 1}"
    caps = _section(document, "keycaps")
    cap = caps.get(input_id)
    return f"{cap} key" if isinstance(cap, str) and cap else input_id


def profile_names(document: Mapping[str, Any]) -> list[str]:
    return sorted(
        name for name, body in _section(document, "profiles").items()
        if isinstance(body, dict) and not name.startswith("_")
    )


def preset_choices(document: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The curated presets, then every other action already used in this keymap.

    Harvesting the file means a binding you made once by hand - in the editor
    or in JSON - is one click away on every other key, labelled with your own
    label, without this module having to know about it.
    """
    choices: list[tuple[str, dict[str, Any]]] = [
        (label, dict(binding)) for label, binding in PRESETS
    ]
    seen = {signature(binding) for _, binding in choices}
    scopes = [_section(document, "bindings")] + [
        body for body in _section(document, "profiles").values() if isinstance(body, dict)
    ]
    for scope in scopes:
        for input_id, binding in scope.items():
            if input_id in _NOT_HARVESTED:
                continue
            if not isinstance(binding, dict) or "action" not in binding:
                continue
            sig = signature(binding)
            if sig in seen:
                continue
            seen.add(sig)
            label = binding.get("label") or f"{binding['action']} (from {input_id})"
            acting = {k: v for k, v in binding.items() if k not in _DESCRIPTIVE}
            choices.append((str(label), acting))
    return choices


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

def _choice(
    key: str,
    label: str,
    writes: Sequence[Write],
    checked: bool | None = None,
    detail: str = "",
) -> MenuItem:
    return MenuItem(
        key=key,
        label=label,
        action=APPLY,
        enabled=True,
        checked=checked,
        detail=detail,
        payload=tuple(writes),
    )


def _submenu(key: str, label: str, children: Sequence[MenuItem], detail: str = "") -> MenuItem:
    return MenuItem(key=key, label=label, enabled=True, detail=detail, children=tuple(children))


def _header(key: str, label: str) -> MenuItem:
    return MenuItem(key=key, label=label, enabled=False)


def _sep(key: str) -> MenuItem:
    return MenuItem(key=key, separator=True)


def _toggle(key: str, label: str, path: Path_, current: Any, default: bool, detail: str = "") -> MenuItem:
    on = bool(default if current is None else current)
    return _choice(key, label, [(path, not on)], checked=on, detail=detail)


# ---------------------------------------------------------------------------
# The submenus
# ---------------------------------------------------------------------------

def _key_choices(
    scope_path: Path_,
    input_id: str,
    current: Any,
    presets: Sequence[tuple[str, dict[str, Any]]],
    fallback: Any = None,
) -> list[MenuItem]:
    """The choice list for one input in one scope (all apps, or a profile)."""
    key_base = ".".join(scope_path + (input_id,))
    items: list[MenuItem] = []
    in_profile = scope_path[0] == "profiles"
    if in_profile:
        items.append(
            _choice(
                f"{key_base}.inherit",
                "Same as all apps",
                [(scope_path + (input_id,), DELETE)],
                checked=current is None,
                detail=_describe(fallback),
            )
        )
        items.append(_sep(f"{key_base}.sep"))
    current_sig = signature(current) if current is not None else None
    for index, (label, binding) in enumerate(presets):
        if not fits(input_id, binding):
            continue
        value = dict(binding)
        value["label"] = label
        items.append(
            _choice(
                f"{key_base}.preset{index}",
                label,
                [(scope_path + (input_id,), value)],
                checked=current_sig == signature(binding),
            )
        )
    return items


def fits(input_id: str, binding: Mapping[str, Any]) -> bool:
    """Can this binding go on this input? Agent-following actions need an Agent Key."""
    if binding.get("action") == "focus_session":
        return input_id.startswith("AG") or "slot" in binding or "project" in binding
    return True


def _describe(binding: Any) -> str:
    if not isinstance(binding, dict):
        return "not set"
    return str(binding.get("label") or binding.get("action") or "")


def _current_label(binding: Any, presets: Sequence[tuple[str, dict[str, Any]]]) -> str:
    if not isinstance(binding, dict):
        return ""
    sig = signature(binding)
    for label, preset in presets:
        if signature(preset) == sig:
            return label
    return _describe(binding)


def keys_menu(document: Mapping[str, Any]) -> MenuItem:
    """Keys ▸ one submenu per input, then one "In <profile>" submenu per profile."""
    presets = preset_choices(document)
    bindings = _section(document, "bindings")
    children: list[MenuItem] = [_header("keys.all", "All apps")]
    for input_id in KEY_INPUTS:
        current = bindings.get(input_id)
        name = input_name(input_id, document)
        shown = _current_label(current, presets)
        children.append(
            _submenu(
                f"keys.bindings.{input_id}",
                f"{name}: {shown}" if shown else name,
                _key_choices(("bindings",), input_id, current, presets),
            )
        )
    profiles = profile_names(document)
    if profiles:
        children.append(_sep("keys.sep.profiles"))
        for profile in profiles:
            body = _section(_section(document, "profiles"), profile)
            rows: list[MenuItem] = []
            for input_id in KEY_INPUTS:
                current = body.get(input_id)
                name = input_name(input_id, document)
                shown = _current_label(current, presets) if current else "same as all apps"
                rows.append(
                    _submenu(
                        f"keys.profiles.{profile}.{input_id}",
                        f"{name}: {shown}",
                        _key_choices(
                            ("profiles", profile), input_id, current, presets,
                            fallback=bindings.get(input_id),
                        ),
                    )
                )
            children.append(_submenu(f"keys.profile.{profile}", f"In {profile}", rows))
    return _submenu("keys", "Keys", children)


def _scroll_state(document: Mapping[str, Any]) -> tuple[bool | None, int | None]:
    """``(clockwise_scrolls_up, step)``, either ``None`` when the dial isn't scrolling."""
    cw = _section(document, "bindings").get("ENC_CW")
    if not isinstance(cw, dict) or cw.get("action") != "scroll":
        return None, None
    y = cw.get("y", 0)
    if not isinstance(y, (int, float)) or y == 0:
        return None, None
    return y < 0, int(abs(y))


def _scroll_writes(up_clockwise: bool, step: int) -> list[Write]:
    cw_y = -step if up_clockwise else step
    cw_word, cc_word = ("up", "down") if up_clockwise else ("down", "up")
    return [
        (("bindings", "ENC_CW"), {"action": "scroll", "y": cw_y, "label": f"dial cw - scroll {cw_word}"}),
        (("bindings", "ENC_CC"), {"action": "scroll", "y": -cw_y, "label": f"dial ccw - scroll {cc_word}"}),
    ]


def dial_menu(document: Mapping[str, Any]) -> MenuItem:
    up, step = _scroll_state(document)
    use_step = step or 60
    use_up = True if up is None else up
    children = [
        _choice("dial.dir.up", "Clockwise scrolls up", _scroll_writes(True, use_step), checked=up is True),
        _choice("dial.dir.down", "Clockwise scrolls down", _scroll_writes(False, use_step), checked=up is False),
        _sep("dial.sep.speed"),
        _header("dial.speed", "Scroll speed"),
    ]
    for label, value in SCROLL_SPEEDS:
        children.append(
            _choice(f"dial.speed.{value}", label, _scroll_writes(use_up, value), checked=step == value)
        )
    return _submenu("dial", "Dial", children)


def stick_menu(document: Mapping[str, Any]) -> MenuItem:
    joystick = _section(document, "joystick")
    mode = joystick.get("mode", "directions")
    children = [
        _choice(
            "stick.mode.directions", "Flick directions (four actions)",
            [(("joystick", "mode"), "directions")], checked=mode == "directions",
            detail="Each flick runs an action - set them under Keys ▸ Stick up/down/left/right.",
        ),
        _choice(
            "stick.mode.pointer", "Move the mouse pointer",
            [(("joystick", "mode"), "pointer")], checked=mode == "pointer",
        ),
        _sep("stick.sep"),
        _toggle(
            "stick.invert", "Invert pointer up/down", ("joystick", "invert_y"),
            joystick.get("invert_y"), False,
        ),
    ]
    return _submenu("stick", "Stick", children)


def lighting_menu(document: Mapping[str, Any], lighting_enabled: bool, supported: bool = True) -> MenuItem:
    lighting = _section(document, "lighting")
    states = _section(lighting, "states")
    levels = {
        state: body.get("brightness")
        for state, body in states.items() if isinstance(body, dict)
    }
    common = set(levels.values())
    current_pct = round(float(common.pop()) * 100) if len(common) == 1 and None not in common else None
    children: list[MenuItem] = [
        MenuItem(
            key="toggle.lighting",
            label="LED Control",
            action="toggle_lighting",
            enabled=supported,
            checked=lighting_enabled,
            detail="Let FreeMicro drive the pad's LEDs from agent state.",
        ),
        _toggle(
            "lighting.spin", "Rainbow while MIC is held", ("lighting", "spin_on_hold"),
            lighting.get("spin_on_hold"), False,
        ),
        _toggle(
            "lighting.battery", "Low-battery alert", ("lighting", "battery", "notify"),
            read_at(lighting, ("battery", "notify")), True,
        ),
    ]
    if levels:
        children.append(_sep("lighting.sep.brightness"))
        children.append(_header("lighting.brightness", "Brightness"))
        for pct in BRIGHTNESS_STEPS:
            writes = [(("lighting", "states", state, "brightness"), pct / 100) for state in sorted(levels)]
            children.append(
                _choice(f"lighting.brightness.{pct}", f"{pct}%", writes, checked=current_pct == pct)
            )
    return _submenu("lighting", "Lighting", children)


def settings_items(
    document: Mapping[str, Any] | None,
    lighting_enabled: bool,
    supported: bool = True,
) -> list[MenuItem]:
    """All the settings submenus, in menu order. Empty when there is no document."""
    if not document:
        return []
    return [
        keys_menu(document),
        dial_menu(document),
        stick_menu(document),
        lighting_menu(document, lighting_enabled, supported),
    ]


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def apply_to(document: Mapping[str, Any], writes: Sequence[Write]) -> dict[str, Any]:
    """A copy of ``document`` with ``writes`` applied. Pure; used by :func:`apply_writes`."""
    edited: dict[str, Any] = copy.deepcopy(dict(document))
    for path, value in writes:
        node = edited
        for key in path[:-1]:
            child = node.get(key)
            if not isinstance(child, dict):
                child = {}
                node[key] = child
            node = child
        if value is DELETE:
            node.pop(path[-1], None)
        else:
            node[path[-1]] = copy.deepcopy(value)
    return edited


def load_document(explicit: Path | None = None) -> tuple[dict[str, Any], Path]:
    """``(document, save_to)`` - the keymap as the editor would load it."""
    from freemicro.webui import configio

    load_from, save_to = configio.resolve_paths(explicit)
    return configio.read_document(load_from), save_to


def apply_writes(writes: Sequence[Write], explicit: Path | None = None) -> dict[str, Any]:
    """Merge ``writes`` onto the keymap on disk, validated and backed up.

    Goes through ``configio.save_document`` with ``base`` set, so only the
    leaves these writes change reach the file - anything edited elsewhere in the
    meantime survives. A genuine clash retries once on a fresh read.
    """
    from freemicro.webui import configio

    for attempt in range(2):
        document, save_to = load_document(explicit)
        edited = apply_to(document, writes)
        try:
            return configio.save_document(save_to, edited, base=document)
        except configio.ConflictError:
            if attempt:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


__all__ = [
    "APPLY",
    "DELETE",
    "KEY_INPUTS",
    "PRESETS",
    "apply_to",
    "apply_writes",
    "dial_menu",
    "input_name",
    "keys_menu",
    "lighting_menu",
    "load_document",
    "preset_choices",
    "settings_items",
    "signature",
    "stick_menu",
]
