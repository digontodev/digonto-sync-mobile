"""The program's texts in the computer's language (English when there is no translation).

i18n/<lang>.json next to this file holds the translations: {"English text": "translated text"}.
DIGONTO_LANG=de (for example) picks a language by hand."""
import json
import locale
import os

_MAP = None


def lang():
    v = os.environ.get("DIGONTO_LANG")
    if not v:
        try:
            from PySide6.QtCore import QLocale
            v = QLocale.system().name()
        except Exception:
            v = (locale.getlocale()[0] or os.environ.get("LANG") or "en")
    return (v or "en").replace("-", "_").split("_")[0].lower()


def tr(s):
    global _MAP
    if _MAP is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n", lang() + ".json")
        try:
            with open(p, encoding="utf-8") as f:
                _MAP = json.load(f)
        except Exception:
            _MAP = {}
    return _MAP.get(s, s)
