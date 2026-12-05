"""Errors with a translation key must let Home Assistant build the translated message.

A positional message next to translation_key stops Home Assistant from generating the
translated text, so REST responses, automation traces and logs show the raw English string.
"""
import ast
import json
import pathlib

COMPONENT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "ha_frigate_privacy"
ERRORS = {"ServiceValidationError", "HomeAssistantError"}


def _raises():
    for path in sorted(COMPONENT.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            keywords = {item.arg: item.value for item in node.keywords}
            if name in ERRORS and "translation_key" in keywords:
                yield path.name, node, keywords["translation_key"]


def _exception_keys(language):
    data = json.loads((COMPONENT / "translations" / f"{language}.json").read_text(encoding="utf-8"))
    return {key for key, value in data.get("exceptions", {}).items() if value.get("message")}


def test_translated_errors_have_no_literal_message():
    literal = [f"{name}:{node.lineno}" for name, node, _ in _raises() if node.args]
    assert literal == []


def test_translation_keys_exist_in_english_and_polish():
    en, pl = _exception_keys("en"), _exception_keys("pl")
    for name, node, key in _raises():
        if isinstance(key, ast.Constant):
            keys = {key.value}
        elif isinstance(key, ast.JoinedStr) and ast.unparse(key) == "f'hard_stop_{code}'":
            keys = {f"hard_stop_{code}" for code in (
                "not_supervisor", "no_frigate_addon", "disabled", "addon_not_selected", "busy", "invalid_duration")}
        else:
            raise AssertionError(f"{name}:{node.lineno} uses an unchecked dynamic translation key")
        assert keys <= en, (name, node.lineno, keys - en)
        assert keys <= pl, (name, node.lineno, keys - pl)
