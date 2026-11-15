"""Two languages of the web editor (gear_xls/i18n): the dictionary, the scan of the interface
modules for Russian text outside it, the language of the account and the session, the German
pages and server answers."""
import ast
import io
import json
import os
import re
import secrets
import shutil
import zipfile
from datetime import date

import bcrypt
import pytest

from conftest import ROOT, lesson
from gear_xls import backup_manager, editor_page, i18n, rooms_routes, runtime_paths

GEAR = ROOT / "gear_xls"
DICTIONARY_FILES = sorted((GEAR / "i18n").glob("*.json"))
PLACEHOLDER = re.compile(r"\{(\w+)\}")
CYRILLIC = re.compile("[Ѐ-ӿ]")
KEY_LITERAL = re.compile(r"""["']((?:%s)\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)["']"""
                         % "|".join(path.stem for path in DICTIONARY_FILES))
TEMPLATE_SLOT = re.compile(r"\{\{ t:([\w.]+) \}\}")

# Modules of the editor pages whose texts reach the user (paths in gear_xls/).
JS_MODULES = [
    "static/auth_ui.js", "static/backup_ui.js", "static/i18n.js", "static/individual_ui.js", "static/lesson_edit.js",
    "static/lesson_gestures.js", "static/lesson_render.js", "static/project_ui.js", "static/rooms_booking.js",
    "static/rooms_report.js", "static/rooms_schedule_focus.js", "static/schedule_search_ui.js",
    "static/schedule_store.js",
    "js_modules/adaptive_text_color.js", "js_modules/add_blocks_main.js", "js_modules/app_initialization.js",
    "js_modules/block_content_sync.js", "js_modules/block_creation_dialog.js", "js_modules/block_resize.js",
    "js_modules/block_utils.js", "js_modules/cell_hover_hint.js", "js_modules/color_utils.js",
    "js_modules/column_delete.js", "js_modules/column_helpers.js", "js_modules/compact_rows.js",
    "js_modules/core.js", "js_modules/delete_blocks.js", "js_modules/dropdown_widget.js",
    "js_modules/editing_update.js", "js_modules/lesson_type_filter.js", "js_modules/menu.js",
    "js_modules/position.js", "js_modules/quick_add_mode.js", "js_modules/trial_ui.js",
    "js_modules/services/block_drop_service.js", "js_modules/services/building_service.js",
    "js_modules/services/grid_snap_service.js",
]
# Not here: excel_db_import.py, whose report button 3 of the GUI shows (the GUI stays Russian).
PY_MODULES = [
    "access.py", "api_messages.py", "api_routes.py", "auth.py", "backup_manager.py", "backup_routes.py",
    "editor_page.py", "excel_db_export.py", "excel_exporter.py", "group_replacement.py", "html_javascript.py",
    "i18n.py", "restore_manager.py", "rooms_report.py", "rooms_routes.py", "schedule_admin_routes.py",
    "schedule_view.py", "server_routes.py",
    "generators/html_coordinator.py", "generators/html_structure_generator.py", "generators/html_table_generator.py",
]
# Headers of the Schedule sheet: the exchange format of the workbook, never translated.
EXCEL_HEADERS = ("Занятие", "Группа", "Преподаватель", "Кабинет", "Здание", "День", "Начало", "Конец",
                 "Продолжительность", "Тип занятия", "Даты (JSON)")
# Literals that are no interface text: (module, text).
NOT_INTERFACE = {
    ("server_routes.py", "Запуск Flask-сервера"),  # checks that the console can print the log
    *(("excel_exporter.py", header) for header in EXCEL_HEADERS),
    ("excel_exporter.py", "Математика"), ("excel_exporter.py", "Иванов И.И."),  # the sample row of __main__
}


def dictionary_files():
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in DICTIONARY_FILES}


# --- Dictionary -------------------------------------------------------------------------------

def test_every_entry_has_both_languages_with_the_same_substitutions():
    total = 0
    for area, entries in dictionary_files().items():
        for key, entry in entries.items():
            assert key.startswith(area + "."), key
            assert set(entry) == set(i18n.LANGS), key
            for lang in i18n.LANGS:
                assert isinstance(entry[lang], str) and entry[lang].strip(), (key, lang)
            assert set(PLACEHOLDER.findall(entry["ru"])) == set(PLACEHOLDER.findall(entry["de"])), key
        total += len(entries)
    assert len(i18n.dictionary()) == total  # no key in two files


def code_keys():
    """{key: modules} of the keys the interface modules name."""
    found = {}
    for module in JS_MODULES + PY_MODULES:
        source = (GEAR / module).read_text(encoding="utf-8")
        for key in KEY_LITERAL.findall(source) + TEMPLATE_SLOT.findall(source):
            found.setdefault(key, set()).add(module)
    return found


def test_keys_named_in_the_code_are_in_the_dictionary():
    used = code_keys()
    missing = {key: sorted(modules) for key, modules in used.items() if key not in i18n.dictionary()}
    assert not missing
    assert len(used) > 300


def test_texts_fill_their_substitutions():
    assert i18n.t("schedule.grid.building", "de", building="Villa") == "Gebäude: Villa"
    assert i18n.t("api.request.expected_lessons", "ru") == "Поле expected_lessons должно быть списком {id, version}."
    assert i18n.t("schedule.page.title", "fr") == "Расписание занятий"
    assert i18n.both("common.login.submit") == "Войти / Anmelden"
    page = i18n.page_globals("de")
    texts = json.loads(re.fullmatch(r"  window\.SCHEDGEN_I18N = (.*);\n", page).group(1))
    assert texts["lang"] == "de" and texts["texts"]["rooms.book.button"] == "Buchen"
    assert not [key for key in texts["texts"] if key.startswith("api.")]


# --- Scan of the interface modules ------------------------------------------------------------

def without_comments(text):
    """Literal text without CSS/JS comments (style and script templates in strings)."""
    return re.sub(r"(?m)^\s*//.*$", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


def python_literals(source):
    """(line, text) of the string literals but docstrings and log or print calls."""
    tree = ast.parse(source)
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.add(id(first.value))
        if isinstance(node, ast.Call):
            func = node.func
            owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
            if owner in ("logger", "logging") or (isinstance(func, ast.Name) and func.id == "print"):
                skipped.update(id(sub) for sub in ast.walk(node))
    return [(node.lineno, node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped]


REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
KEYWORDS_BEFORE_VALUE = {"return", "typeof", "case", "in", "of", "new", "delete", "void", "throw", "else", "do"}


def js_literals(source):
    """(line, text) of the string and template literal parts outside comments and console.* calls."""
    found = []
    n = len(source)
    calls = []  # per open parenthesis: inside a console.* call
    state = {"line": 1, "prev": "", "chain": ""}

    def add(line, text):
        if not any(calls):
            found.append((line, text))

    def template(i):
        parts, start = [], state["line"]
        while i < n:
            c = source[i]
            if c == "\\":
                parts.append(source[i:i + 2])
                i += 2
                continue
            if c == "`":
                add(start, "".join(parts))
                return i + 1
            if source.startswith("${", i):
                add(start, "".join(parts))
                parts = []
                i = code(i + 2, closing=True)
                start = state["line"]
                continue
            if c == "\n":
                state["line"] += 1
            parts.append(c)
            i += 1
        return i

    def code(i, closing=False):
        depth = 0
        while i < n:
            c = source[i]
            if c == "\n":
                state["line"] += 1
                i += 1
            elif c in " \t\r":
                i += 1
            elif source.startswith("//", i):
                end = source.find("\n", i)
                i = n if end < 0 else end
            elif source.startswith("/*", i):
                end = source.find("*/", i + 2) + 2
                state["line"] += source.count("\n", i, end)
                i = end
            elif c in "'\"":
                j, parts, start = i + 1, [], state["line"]
                while j < n and source[j] != c:
                    if source[j] == "\\":
                        parts.append(source[j:j + 2])
                        j += 2
                        continue
                    parts.append(source[j])
                    j += 1
                add(start, "".join(parts))
                i, state["prev"] = j + 1, "a"
            elif c == "`":
                i = template(i + 1)
                state["prev"] = "a"
            elif c == "/" and (state["prev"] in REGEX_AFTER or state["prev"] in ("", "kw")):
                j, in_class = i + 1, False
                while j < n and source[j] != "\n" and (source[j] != "/" or in_class):
                    if source[j] == "\\":
                        j += 1
                    elif source[j] == "[":
                        in_class = True
                    elif source[j] == "]":
                        in_class = False
                    j += 1
                i = j + 1
                while i < n and source[i].isalpha():
                    i += 1
                state["prev"] = "a"
            elif c.isalnum() or c in "_$":
                j = i
                while j < n and (source[j].isalnum() or source[j] in "_$"):
                    j += 1
                word = source[i:j]
                state["chain"] = state["chain"] + word if state["chain"].endswith(".") else word
                state["prev"] = "kw" if word in KEYWORDS_BEFORE_VALUE else "a"
                i = j
            elif c == ".":
                state["chain"] += "."
                state["prev"] = "."
                i += 1
            elif c == "(":
                calls.append(state["chain"].startswith("console."))
                state["chain"], state["prev"] = "", "("
                i += 1
            elif c == ")":
                if calls:
                    calls.pop()
                state["chain"], state["prev"] = "", ")"
                i += 1
            elif c == "{":
                depth += 1
                state["chain"], state["prev"] = "", "{"
                i += 1
            elif c == "}":
                if closing and depth == 0:
                    return i + 1
                depth -= 1
                state["chain"], state["prev"] = "", "}"
                i += 1
            else:
                state["chain"], state["prev"] = "", c
                i += 1
        return i

    code(0)
    return found


def russian_outside_dictionary(module):
    source = (GEAR / module).read_text(encoding="utf-8")
    literals = python_literals(source) if module.endswith(".py") else js_literals(source)
    return [f"{module}:{line}: {text[:80]!r}" for line, text in literals
            if CYRILLIC.search(without_comments(text)) and (module, text) not in NOT_INTERFACE]


def test_interface_modules_have_no_russian_text_outside_the_dictionary():
    found = [problem for module in JS_MODULES + PY_MODULES for problem in russian_outside_dictionary(module)]
    assert not found, "\n".join(found)


def test_the_scan_finds_russian_text_and_skips_comments_and_logs(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "GEAR", tmp_path)
    (tmp_path / "x.js").write_text(
        '// комментарий\nconsole.warn("журнал", f("не", "журнал"));\nvar a = /[а-я]/.test(b) ? `текст ${c("вложенный")}` : "";\n'
        'var css = "/* стиль */ a {}";\n', encoding="utf-8")
    (tmp_path / "x.py").write_text('"""Докстрока."""\nlogger.info("журнал")\nTEXT = "текст"\n', encoding="utf-8")
    assert [problem.split(": ", 1)[1] for problem in russian_outside_dictionary("x.js")] == [
        "'текст '", "'вложенный'"]
    assert [problem.split(": ", 1)[1] for problem in russian_outside_dictionary("x.py")] == ["'текст'"]


def test_every_script_of_the_pages_is_scanned():
    scanned = set(JS_MODULES)
    for path in editor_page.HEAD_SCRIPTS + editor_page.PAGE_SCRIPTS:
        assert path in scanned, path
    embedded = re.findall(r"js_modules\.get\('([\w/]+)'", (GEAR / "html_javascript.py").read_text(encoding="utf-8"))
    assert len(embedded) > 20
    for name in embedded:
        assert f"js_modules/{name}.js" in scanned, name
    for path in re.findall(r'"(static/[\w.]+\.js)"', (GEAR / "rooms_routes.py").read_text(encoding="utf-8")):
        assert path in scanned, path


# --- Language of the session --------------------------------------------------------------------

def copy_page_assets():
    for folder in ("static", "js_modules"):
        target = os.path.join(runtime_paths.get_gear_xls_dir(), folder)
        if not os.path.isdir(target):
            shutil.copytree(GEAR / folder, target)


def page_language(html):
    data = json.loads(re.search(r"window\.SCHEDGEN_I18N = (.*?);\n", html).group(1))
    return re.search(r"<html lang=['\"](\w+)['\"]>", html).group(1), data["lang"], data["texts"]


def write_users(*users):
    secret = secrets.token_hex(8)  # a fresh password of this test only
    password_hash = bcrypt.hashpw(secret.encode(), bcrypt.gensalt(rounds=4)).decode()
    with open(runtime_paths.get_users_json_path(), "w", encoding="utf-8") as target:
        json.dump({"users": [{**user, "password_hash": password_hash} for user in users]}, target)
    return secret


def login(api, name, secret):
    client = api.app.test_client()
    assert client.post("/login", data={"login": name, "password": secret}).status_code == 302
    return client


def test_language_comes_from_the_account_and_the_switch_lasts_until_logout(schedule_api):
    api = schedule_api
    copy_page_assets()
    secret = write_users(
        {"login": "lead_one", "display_name": "Lead One", "role": "project_lead", "projects": ["frauentreff"],
         "lang": "de"},
        {"login": "editor_one", "display_name": "Editor One", "role": "editor"},
        {"login": "viewer_one", "display_name": "Viewer One", "role": "viewer", "lang": "fr"},
    )
    lead = login(api, "lead_one", secret)
    html = lead.get("/schedule").get_data(as_text=True)
    assert page_language(html)[:2] == ("de", "de")
    assert "<title>Stundenplan</title>" in html and "Spalte hinzufügen" in html and "Gebäude: Villa" in html
    rooms = lead.get("/rooms").get_data(as_text=True)
    assert '<html lang="de">' in rooms and "<title>Räume - SchedGen</title>" in rooms
    assert "Belegungstabelle der Räume anzeigen" in rooms and "{{" not in rooms

    # The switch: Russian until the logout, then the language of the account again.
    assert lead.post("/api/ui-language", json={"lang": "ru"}).json == {"ok": True, "lang": "ru"}
    html = lead.get("/schedule").get_data(as_text=True)
    assert page_language(html)[:2] == ("ru", "ru") and "<title>Расписание занятий</title>" in html
    refused = lead.post("/api/ui-language", json={"lang": "fr"})
    assert refused.status_code == 400 and refused.json["error"] == "Неизвестный язык интерфейса."
    lead.post("/logout")
    assert lead.post("/api/ui-language", json={"lang": "ru"}).status_code == 401
    lead = login(api, "lead_one", secret)
    assert page_language(lead.get("/schedule").get_data(as_text=True))[:2] == ("de", "de")

    # No field or an unknown language: Russian.
    for name in ("editor_one", "viewer_one"):
        html = login(api, name, secret).get("/schedule").get_data(as_text=True)
        language, _, texts = page_language(html)
        assert language == "ru" and texts["common.nav.rooms"] == "Аудитории"


def test_session_without_language_is_russian(schedule_api):
    copy_page_assets()
    client = schedule_api.client("editor_one", "editor")
    html = client.get("/schedule").get_data(as_text=True)
    assert page_language(html)[:2] == ("ru", "ru")
    assert "<h2>Здание: Villa</h2>" in html and "&#9776; Меню" in html
    rooms = client.get("/rooms").get_data(as_text=True)
    assert "<title>Аудитории - SchedGen</title>" in rooms and "Показать таблицу занятости аудиторий" in rooms
    assert rooms_routes.ROOMS_PAGE_TEMPLATE.count("{{ t:") == len(TEMPLATE_SLOT.findall(rooms_routes.ROOMS_PAGE_TEMPLATE))


def test_login_page_is_in_both_languages(schedule_api):
    client = schedule_api.app.test_client()
    page = client.get("/login").get_data(as_text=True)
    assert "SchedGen - Вход / Anmelden" in page and "Логин / Benutzername" in page and "Войти / Anmelden" in page
    failed = client.post("/login", data={"login": "nobody", "password": "x"}).get_data(as_text=True)
    assert "Неверный логин или пароль / Benutzername oder Passwort falsch" in failed


def test_server_answers_in_the_language_of_the_session(schedule_api):
    api = schedule_api
    api.seed(lesson("individual"))
    lead = api.client("lead_one", "project_lead", ["frauentreff"], lang="de")
    occupied = lead.post("/api/lessons", json={"epoch": 1, "lesson": lesson("project")})
    assert occupied.status_code == 409 and occupied.json["code"] == "ROOM_OCCUPIED"
    assert occupied.json["error"].startswith("Der Raum ist zu dieser Zeit bereits belegt.")
    forbidden = lead.post("/api/lessons", json={"epoch": 1, "lesson": lesson("individual", room="2.01")})
    assert forbidden.json["code"] == "FORBIDDEN" and forbidden.json["error"].startswith("Keine Berechtigung:")
    invalid = lead.post("/api/lessons", json={"epoch": 1, "lesson": lesson(
        "project", room="2.01", start_time="12:00", end_time="11:00")})
    assert invalid.json["code"] == "VALIDATION_ERROR" and invalid.json["error"] == "Das Ende muss nach dem Beginn liegen."
    missing = lead.post("/api/lessons", json={"epoch": 1, "lesson": lesson("project", room="2.01", subject="")})
    assert missing.json["error"] == "Das Feld „Fach“ ist nicht ausgefüllt."

    russian = api.client("lead_two", "project_lead", ["frauentreff"])
    assert russian.post("/api/lessons", json={"epoch": 1, "lesson": lesson("project")}).json["error"].startswith(
        "Аудитория в это время уже занята.")


def test_page_without_database_in_german(schedule_api):
    os.remove(schedule_api.db_path)
    response = schedule_api.client("lead_one", "project_lead", ["frauentreff"], lang="de").get("/schedule")
    assert response.status_code == 503
    page = response.get_data(as_text=True)
    assert "<html lang='de'>" in page and "Die Stundenplan-Datenbank ist nicht erreichbar" in page


def test_admin_tools_answer_in_the_language_of_the_session(schedule_api, monkeypatch):
    monkeypatch.setattr(backup_manager, "_daily_done", {})
    monkeypatch.setattr(backup_manager, "_daily_retry_at", {})
    admin = schedule_api.client("admin_de", "admin", lang="de")
    russian = schedule_api.client("admin_one", "admin")

    export = admin.post("/export_to_excel")
    assert export.json["error"] == "Die Datenbank enthält keine Einträge: Es gibt nichts zu exportieren."
    assert admin.post("/api/schedule/new", json={}).json["error"] == "Der neue Stundenplan muss bestätigt werden."
    upload = admin.post("/api/backups/upload", data={"file": (io.BytesIO(b"not a zip"), "copy.zip")},
                        content_type="multipart/form-data")
    assert upload.json["code"] == "INVALID_BACKUP_ZIP" and upload.json["error"] == "Die Datei ist kein ZIP-Archiv."

    # The daily copy and a safety backup of «Новое расписание» made in German, a broken archive.
    auto = backup_manager.ensure_daily_backup(date(2026, 10, 1))
    assert admin.post("/api/schedule/new", json={"confirm": True}).json["ok"]
    broken = "schedgen_backup_20260101_000000_0000abcd"
    with open(backup_manager.get_backup_path(broken), "wb") as target:
        target.write(b"not a zip")
    restore = admin.post(f"/api/backups/{auto['id']}/restore", json={})
    assert restore.json["error"] == "Die Wiederherstellung muss bestätigt werden."

    def listed(client):
        backups = {item["backup_kind"]: item for item in client.get("/api/backups").json["backups"]}
        return [(backups[kind]["created_by_display_name"], backups[kind]["comment"]) for kind in ("auto", "safety")], \
            backups[None]["invalid_reason"]

    assert listed(admin) == ([("Automatisch", "Tägliche automatische Sicherung"),
                              ("Admin_De", "Vor dem Anlegen eines neuen Stundenplans")], "Die Datei ist kein ZIP-Archiv.")
    assert listed(russian) == ([("Автоматически", "Ежедневная автокопия"),
                                ("Admin_De", "Vor dem Anlegen eines neuen Stundenplans")], "Файл не является ZIP-архивом.")
    with zipfile.ZipFile(backup_manager.get_backup_path(auto["id"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert (manifest["created_by_display_name"], manifest["comment"]) == ("Автоматически", "Ежедневная автокопия")
