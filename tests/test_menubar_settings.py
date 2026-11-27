"""The settings submenus: every choice must validate, and writes must merge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from freemicro import padconfig
from freemicro.menubar import settings
from freemicro.menubar.model import Snapshot, build_menu, menu_item
from freemicro.webui import configio


@pytest.fixture
def document():
    return json.loads(padconfig.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def _all_choices(items):
    for item in items:
        if item.action == settings.APPLY:
            yield item
        yield from _all_choices(item.children)


def _with_profile(document):
    doc = settings.apply_to(
        document,
        [(("profiles", "Claude", "ACT06"), {"action": "key", "key": "escape", "label": "esc"})],
    )
    return doc


def test_every_choice_in_every_submenu_validates(document):
    doc = _with_profile(document)
    items = settings.settings_items(doc, lighting_enabled=True)
    choices = list(_all_choices(items))
    assert len(choices) > 100
    for choice in choices:
        edited = settings.apply_to(doc, choice.payload)
        padconfig.parse(configio.normalise(edited))  # raises on anything invalid


@pytest.mark.parametrize("label,binding", settings.PRESETS)
def test_each_preset_is_valid_on_every_key(document, label, binding):
    for input_id in settings.KEY_INPUTS:
        if not settings.fits(input_id, binding):
            continue
        edited = settings.apply_to(document, [(("bindings", input_id), dict(binding, label=label))])
        padconfig.parse(configio.normalise(edited))


def test_current_preset_is_checked(document):
    doc = settings.apply_to(document, [(("bindings", "ACT08"), {"action": "key", "key": "escape"})])
    menu = settings.keys_menu(doc)
    act08 = menu_item(list(menu.children), "keys.bindings.ACT08")
    checked = [c.label for c in act08.children if c.checked]
    assert checked == ["Escape"]
    assert act08.label.endswith(": Escape")


def test_profile_rows_offer_inherit_and_delete_the_override(document):
    doc = _with_profile(document)
    menu = settings.keys_menu(doc)
    row = menu_item(list(menu.children), "keys.profiles.Claude.ACT06")
    inherit = row.children[0]
    assert inherit.label == "Same as all apps"
    assert inherit.checked is False
    edited = settings.apply_to(doc, inherit.payload)
    assert "ACT06" not in edited["profiles"]["Claude"]


def test_harvested_bindings_become_presets_but_dial_turns_do_not(document):
    custom = {"action": "text", "text": "hello", "label": "say hello"}
    doc = settings.apply_to(document, [(("bindings", "ACT09"), custom)])
    labels = [label for label, _ in settings.preset_choices(doc)]
    assert "say hello" in labels
    assert not any(label.startswith("dial c") for label in labels)


def test_dial_direction_writes_both_turns(document):
    menu = settings.dial_menu(document)
    down = menu_item(list(menu.children), "dial.dir.down")
    edited = settings.apply_to(document, down.payload)
    cw, cc = edited["bindings"]["ENC_CW"], edited["bindings"]["ENC_CC"]
    assert cw["action"] == cc["action"] == "scroll"
    assert cw["y"] > 0 > cc["y"]
    assert settings.dial_menu(edited).children[1].checked is True


def test_brightness_sets_every_state(document):
    menu = settings.lighting_menu(document, lighting_enabled=True)
    half = menu_item(list(menu.children), "lighting.brightness.50")
    edited = settings.apply_to(document, half.payload)
    levels = {body["brightness"] for body in edited["lighting"]["states"].values()}
    assert levels == {0.5}
    again = settings.lighting_menu(edited, lighting_enabled=True)
    assert menu_item(list(again.children), "lighting.brightness.50").checked is True


def test_apply_writes_merges_onto_disk_and_keeps_a_backup(tmp_path: Path, document):
    path = tmp_path / "keymap.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    wanted = "directions" if document["joystick"]["mode"] == "pointer" else "pointer"
    report = settings.apply_writes([(("joystick", "mode"), wanted)], explicit=path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["joystick"]["mode"] == wanted
    assert report["changed"] == ["joystick.mode"]
    assert Path(report["backup"]).exists()


def test_apply_writes_rejects_an_invalid_value(tmp_path: Path, document):
    path = tmp_path / "keymap.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(padconfig.PadConfigError):
        settings.apply_writes([(("joystick", "mode"), "teleport")], explicit=path)
    assert path.read_text(encoding="utf-8") == before


def test_build_menu_nests_settings_and_app_rows(document):
    items = build_menu(Snapshot(lighting_enabled=True, app_mode=True, login_item=True), document)
    keys = [item.key for item in items]
    assert keys.index("keys") < keys.index("config") < keys.index("login")
    assert menu_item(items, "toggle.lighting").checked is True
    assert menu_item(items, "config").action == "open_config_window"
    assert menu_item(items, "login").checked is True


def test_build_menu_without_a_document_keeps_the_flat_led_switch():
    items = build_menu(Snapshot(lighting_enabled=False))
    assert [i.key for i in items if i.key == "toggle.lighting"] == ["toggle.lighting"]
    assert menu_item(items, "keys") is None
    assert menu_item(items, "login") is None
