#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Модуль с маршрутами для веб-сервера Flask.

Данные расписания отдаёт и меняет JSON API на базе SQLite (gear_xls.api_routes),
страницу редактора строит gear_xls.editor_page, экспорт в Excel и «Новое расписание» —
gear_xls.schedule_admin_routes; здесь — вход, страницы, статика, проверки запросов и
запуск сервера.
"""

import logging
import os
import sys
from datetime import timedelta

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template_string,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_cors import CORS

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(THIS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

from gear_xls.log_policy import QuietPollingFilter, server_log_handler
from gear_xls.runtime_paths import (
    HEALTH_MARKER,
    ensure_runtime_dirs,
    get_excel_exports_dir,
    get_js_modules_dir,
    get_project_root,
    get_project_root_id,
    get_server_log_path,
    get_static_dir,
    load_server_config,
    set_project_root_env,
)

from gear_xls import (
    access, api_routes, backup_routes, editor_page, i18n, presence, rooms_report, rooms_routes, schedule_admin_routes,
)
from gear_xls.auth import authenticate, current_user, get_or_create_secret_key, login_required


def _build_log_handlers():
    ensure_runtime_dirs()
    handlers = [server_log_handler(get_server_log_path())]
    if _stdout_supports_text("Запуск Flask-сервера"):
        handlers.insert(0, logging.StreamHandler(sys.stdout))
    return handlers


def _stdout_supports_text(text: str) -> bool:
    stream = getattr(sys, "stdout", None)
    if stream is None:
        return False
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except Exception:
        return False
    return True


def configure_logging():
    if getattr(configure_logging, "_configured", False):
        return
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    for handler in _build_log_handlers():
        handler.setFormatter(formatter)
        root_logger.addHandler(handler)
    logging.getLogger("werkzeug").addFilter(QuietPollingFilter())
    configure_logging._configured = True


configure_logging()
logger = logging.getLogger("server_routes")

app = Flask(__name__)
app.secret_key = get_or_create_secret_key()
app.permanent_session_lifetime = timedelta(hours=8)
app.config["SESSION_COOKIE_NAME"] = f"schedgen_session_{get_project_root_id()}"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
CORS(app, resources={r"/api/spiski/*": {"origins": "*"}})


@app.before_request
def ensure_json_401_for_api():
    if request.path.startswith("/api/") and request.method != "OPTIONS" and session.get("login") is None:
        return jsonify({"ok": False, "error": "Unauthorized", "code": "UNAUTHORIZED"}), 401


@app.before_request
def csrf_same_origin_check():
    """Reject mutating requests whose Origin header does not match the server."""
    if request.method not in ("POST", "PUT", "DELETE", "PATCH"):
        return
    if request.path in ("/login",):
        return
    origin = request.headers.get("Origin", "")
    if not origin:
        return  # No Origin: same-origin sendBeacon / form submit — allow
    scheme = "https" if request.is_secure else "http"
    expected = f"{scheme}://{request.host}"
    if origin != expected:
        logger.warning(
            "CSRF: rejected %s %s — Origin %r != %r",
            request.method, request.path, origin, expected,
        )
        return jsonify({"error": "Forbidden", "code": "CSRF_FAILED"}), 403


@app.after_request
def set_no_store_for_api(response):
    if request.path.startswith("/api/") or request.path == "/schedule":
        response.headers["Cache-Control"] = "no-store"
    return response

# Before the login no language is known: every text in Russian and German (gear_xls.i18n.both).
LOGIN_PAGE_TEMPLATE = """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>{{ texts.heading }} - SchedGen</title>
<style>
body{font-family:sans-serif;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;background:#f5f5f5}
.login-box{background:#fff;padding:2rem;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,.15);width:320px}
h2{margin-top:0}input{width:100%;box-sizing:border-box;padding:.5rem;margin:.5rem 0 1rem;border:1px solid #ccc;border-radius:4px}
button{width:100%;padding:.6rem;background:#1a73e8;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:1rem}
.error{color:red;margin-bottom:1rem}
</style></head><body>
<div class="login-box">
<h2>SchedGen - {{ texts.heading }}</h2>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
<form method="post">
<label>{{ texts.user }}<input name="login" type="text" autocomplete="username" required></label>
<label>{{ texts.password_label }}<input name="password" type="password" autocomplete="current-password" required></label>
<button type="submit">{{ texts.submit }}</button>
</form>
</div></body></html>"""
LOGIN_TEXTS = {"heading": "common.login.heading", "user": "common.login.user",
               "password_label": "common.login.password", "submit": "common.login.submit"}
ROOMS_PAGE_TEMPLATE = rooms_routes.ROOMS_PAGE_TEMPLATE

rooms_routes.configure(login_required, current_user, rooms_report, ROOMS_PAGE_TEMPLATE)
app.register_blueprint(rooms_routes.bp)
app.register_blueprint(api_routes.bp)
app.register_blueprint(backup_routes.bp)
app.register_blueprint(schedule_admin_routes.bp)


@app.route("/js_modules/<path:filename>")
def serve_js_modules(filename):
    return send_from_directory(get_js_modules_dir(), filename)


@app.route("/static/<path:filename>")
def serve_static(filename):
    return send_from_directory(get_static_dir(), filename)


@app.route("/login", methods=["GET", "POST"])
def login():
    error_msg = None
    if request.method == "POST":
        login_value = (request.form.get("login") or "").strip()
        password = request.form.get("password") or ""
        user = authenticate(login_value, password)
        if user:
            session.permanent = True
            session["login"] = user.get("login")
            session["display_name"] = user.get("display_name")
            session["role"] = user.get("role")
            session["projects"] = access.session_projects(user)
            session["lang"] = i18n.normalize(user.get("lang"))
            return redirect(url_for("schedule"))
        error_msg = i18n.both("common.login.error")
    texts = {name: i18n.both(key) for name, key in LOGIN_TEXTS.items()}
    return render_template_string(LOGIN_PAGE_TEMPLATE, error=error_msg, texts=texts)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/api/ui-language", methods=["POST"])
@login_required
def ui_language():
    """The language of the interface until the logout; the next login takes the account's again."""
    data = request.get_json(silent=True)
    lang = data.get("lang") if isinstance(data, dict) else None
    if lang not in i18n.LANGS:
        return jsonify({"ok": False, "code": "VALIDATION_ERROR",
                        "error": i18n.t("api.language.invalid", i18n.session_lang())}), 400
    session["lang"] = lang
    return jsonify({"ok": True, "lang": lang})


@app.route("/schedule")
@login_required
def schedule():
    return editor_page.schedule_page(current_user())


@app.route("/")
def index():
    logger.info("Получен запрос к корневому маршруту")
    return "Excel Export Server is running! Access /export_to_excel via POST request to export schedule."


@app.route("/health")
def health():
    root = get_project_root()
    config = load_server_config(root, include_env=True)
    return jsonify(
        {
            "ok": True,
            "marker": HEALTH_MARKER,
            "project_root": root,
            "project_root_id": get_project_root_id(root),
            "host": config["host"],
            "port": config["port"],
            "active_users": presence.active_count(),
        }
    )


def run_server(host=None, port=None, project_root=None):
    root = set_project_root_env(project_root)
    ensure_runtime_dirs(root)
    os.makedirs(get_excel_exports_dir(root), exist_ok=True)
    config = load_server_config(root, include_env=True)
    host = host or config["host"]
    port = int(port or config["port"])
    os.environ["HOST"] = str(host)
    os.environ["PORT"] = str(port)
    logger.info("Запуск Flask-сервера на %s:%s (project_root=%s)", host, port, root)
    if getattr(sys, "stdout", None) is not None:
        print(f"=== Flask export server starting on {host}:{port} ===")
        print(f"=== Log file: {get_server_log_path(root)} ===")
    app.run(debug=False, host=host, port=port)


if __name__ == "__main__":
    run_server()
