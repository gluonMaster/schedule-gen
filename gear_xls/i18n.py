"""Texts of the editor interface in Russian and German: the dictionary gear_xls/i18n/*.json.

A file of the dictionary maps a key to {"ru": text, "de": text}; a text is plain text with
named substitutions {name}, the markup stays in the code. A key starts with the name of its
file (common.*, schedule.*, api.*, ...). The server answers in the language of the session:
the "lang" of the users.json record at the login, changed by POST /api/ui-language until the
logout; a session without it is Russian. The pages get the texts of their language for
static/i18n.js (window.SchedGenI18n.t), the texts of the server answers (api.*) excepted.
"""
import json
import logging
import os
import re

LANGS = ("ru", "de")
DEFAULT_LANG = "ru"
DICTIONARY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n")
# Server answers only: the browser shows the "error" of an answer as it is.
SERVER_ONLY_PREFIXES = ("api.",)
_PARAM = re.compile(r"\{(\w+)\}")
_dictionary = None

logger = logging.getLogger(__name__)


def normalize(lang):
    """A supported language; anything else (None too) is Russian."""
    return lang if lang in LANGS else DEFAULT_LANG


def dictionary():
    """{key: {"ru": ..., "de": ...}} of all files; a key in two files is an error."""
    global _dictionary
    if _dictionary is None:
        entries = {}
        for name in sorted(os.listdir(DICTIONARY_DIR)):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(DICTIONARY_DIR, name), encoding="utf-8") as source:
                for key, entry in json.load(source).items():
                    if key in entries:
                        raise ValueError(f"i18n key {key} is defined twice ({name})")
                    entries[key] = entry
        _dictionary = entries
    return _dictionary


def text(key, lang):
    """The text of the key in the language; a missing one is the Russian text (or the key)
    and a warning in the log. tests/test_i18n.py keeps the dictionary complete."""
    entry = dictionary().get(key)
    if entry is None:
        logger.warning("i18n key missing: %s", key)
        return key
    value = entry.get(normalize(lang))
    if not value:
        logger.warning("i18n text missing: %s (%s)", key, lang)
        value = entry.get(DEFAULT_LANG) or key
    return value


def fill(template, params):
    return _PARAM.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), template)


def t(key, lang, **params):
    return fill(text(key, lang), params)


def both(key, separator=" / "):
    """Russian and German at once: the login page, before any language is known."""
    return separator.join(text(key, lang) for lang in LANGS)


def session_lang():
    """The language of the request's session (Russian outside a request)."""
    from flask import has_request_context, session

    return normalize(session.get("lang")) if has_request_context() else DEFAULT_LANG


def client_texts(lang):
    """{key: text} of a page: every text of the language but the server answers."""
    return {key: text(key, lang) for key in dictionary() if not key.startswith(SERVER_ONLY_PREFIXES)}


def page_globals(lang):
    """window.SCHEDGEN_I18N of a page, read by static/i18n.js before every module."""
    data = {"lang": normalize(lang), "texts": client_texts(lang)}
    # "<" never reaches the HTML parser, so a text cannot close the script element.
    return "  window.SCHEDGEN_I18N = " + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c") + ";\n"
