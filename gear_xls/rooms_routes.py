import html
import json
import re

from flask import Blueprint, jsonify, make_response

from gear_xls import access, i18n
from gear_xls.asset_versions import asset_url


ROOMS_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="{{ lang }}">
<head>
<meta charset="utf-8">
<title>{{ t:rooms.page.title }} - SchedGen</title>
<link rel="stylesheet" href="{{ nav_css }}">
<style>
body { font-family: sans-serif; margin: 0; padding-top: calc(var(--schedgen-nav-height) + 4px); background: #fafafa; }
#rooms-controls { padding: 12px 16px; background: #fff; border-bottom: 1px solid #ddd;
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center; position: sticky;
    top: var(--schedgen-nav-height); z-index: 8000; }
#rooms-controls label { font-size: 13px; }
#rooms-controls select, #rooms-controls input[type=text], #rooms-controls input[type=number], #rooms-controls input[type=time] {
    padding: 4px 8px; border: 1px solid #ccc; border-radius: 4px; font-size: 13px; }
#search-mode { width: 220px; }
#search-box { width: 220px; }
#duration-minutes { width: 110px; }
#time-from, #time-to { width: 120px; }
#rooms-table-wrap { overflow-x: auto; padding: 12px 16px; }
#rooms-table-wrap[hidden] { display: none; }
#btn-toggle-rooms-table { padding: 4px 10px; border: 1px solid #9aa7b5; border-radius: 4px;
    background: #fff; cursor: pointer; font-size: 13px; }
#btn-toggle-rooms-table:hover { background: #f1f5f9; }
table.rooms-table { border-collapse: collapse; font-size: 12px; min-width: 600px; }
table.rooms-table th, table.rooms-table td {
    border: 1px solid #ddd; padding: 3px 6px; text-align: center; white-space: nowrap; }
table.rooms-table th { background: #f0f4f8; }
td.slot-busy { background: #b3d4f5; cursor: default; }
td.slot-busy-ind { background: #c8e6c9; cursor: default; }
td.slot-booking { font-weight: 600; cursor: default; }
td.slot-free { background: #fff; }
#free-windows { padding: 12px 16px; font-size: 13px; }
#free-windows h3 { margin: 0 0 8px; }
#free-windows h4 { margin: 12px 0 6px; font-size: 13px; color: #355; }
#free-windows ul { margin: 0; padding-left: 20px; }
#rooms-navigation-status { margin: 10px 16px 0; padding: 10px 12px; border-radius: 6px;
    border: 1px solid #c8d4e0; background: #f8fbff; color: #1f3349; font-size: 13px; }
#rooms-navigation-status[hidden] { display: none; }
#rooms-navigation-status.error { border-color: #f0b4b4; background: #fff5f5; color: #8a1f1f; }
#rooms-navigation-status.success { border-color: #a8d5b5; background: #f3fff6; color: #1f6f35; }
#rooms-navigation-status button { margin-left: 10px; padding: 4px 10px; border: 1px solid #9aa7b5;
    border-radius: 4px; background: #fff; cursor: pointer; font-size: 12px; }
#rooms-navigation-status button:hover { background: #f1f5f9; }
.report-summary { margin-bottom: 12px; color: #223; }
.available-report-building {
    margin: 14px 0; padding: 12px 14px; background: #fff; border: 1px solid #dde4ec; border-radius: 8px;
}
.available-report-building h3 { margin: 0 0 8px; }
.available-report-floor + .available-report-floor {
    border-top: 1px solid #eef2f6; margin-top: 10px; padding-top: 10px;
}
.available-report-room-list { margin: 0; padding-left: 20px; }
.available-report-room { margin: 4px 0; }
.available-report-room-title { display: inline-block; min-width: 48px; font-weight: 600; }
.available-report-window-list { display: inline; margin: 0; padding: 0; list-style: none; }
.available-report-window-item { display: inline; }
.available-report-window-item + .available-report-window-item::before { content: "; "; }
.available-room-link { border: 0; padding: 0; background: none; color: #0b57d0; cursor: pointer;
    font: inherit; text-decoration: underline; text-underline-offset: 2px; }
.available-room-link:hover { color: #063b8f; }
.available-room-link:disabled { color: #667085; cursor: wait; text-decoration: none; }
.day-toggle { display: inline-block; margin: 0 2px; }
.day-toggle input { display: none; }
.day-toggle label { display: inline-block; padding: 3px 8px; border: 1px solid #aaa;
    border-radius: 4px; cursor: pointer; font-size: 12px; background: #fff; }
.day-toggle input:checked + label { background: #1a73e8; color: #fff; border-color: #1a73e8; }
</style>
</head>
<body>
<script>
  window.CURRENT_USER = {{ current_user }};
  window.USER_ROLE = {{ user_role }};
  window.DISPLAY_NAME = {{ display_name }};
{{ page_globals }}</script>
<script src="{{ i18n_js }}"></script>
<div id="rooms-controls">
  <label>{{ t:rooms.controls.mode }}
    <select id="search-mode">
      <option value="room">{{ t:rooms.controls.mode_room }}</option>
      <option value="available">{{ t:rooms.controls.mode_available }}</option>
    </select>
  </label>
  <label>{{ t:rooms.controls.building }}
    <select id="filter-building">
      <option value="">{{ t:rooms.filter.all }}</option>
    </select>
  </label>
  <label id="filter-room-wrap">{{ t:rooms.controls.room }}
    <select id="filter-room">
      <option value="">{{ t:rooms.filter.all }}</option>
    </select>
  </label>
  <span id="day-filter-group" class="rooms-day-filter">{{ t:rooms.controls.days }}
    <span class="day-toggle"><input type="checkbox" id="d-all" checked><label for="d-all">{{ t:rooms.controls.all_days }}</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Mo"><label for="d-Mo">Mo</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Di"><label for="d-Di">Di</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Mi"><label for="d-Mi">Mi</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Do"><label for="d-Do">Do</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Fr"><label for="d-Fr">Fr</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-Sa"><label for="d-Sa">Sa</label></span>
    <span class="day-toggle"><input type="checkbox" id="d-So"><label for="d-So">So</label></span>
  </span>
  <label id="search-box-wrap">{{ t:rooms.controls.search }}
    <input type="text" id="search-box" placeholder="0.06 Kolibri ..." autocomplete="off" list="room-suggestions">
    <datalist id="room-suggestions"></datalist>
  </label>
  <label>{{ t:rooms.controls.duration }}
    <input type="number" id="duration-minutes" min="1" step="5" placeholder="90" autocomplete="off">
  </label>
  <label id="time-from-wrap" hidden>{{ t:rooms.controls.from }}
    <input type="time" id="time-from" step="900" autocomplete="off">
  </label>
  <label id="time-to-wrap" hidden>{{ t:rooms.controls.to }}
    <input type="time" id="time-to" step="900" autocomplete="off">
  </label>
  <button id="btn-search">{{ t:rooms.search.find }}</button>
  <button id="btn-refresh" title="{{ t:rooms.controls.refresh }}">&#8635;</button>
  <button id="btn-toggle-rooms-table" type="button" aria-expanded="false">{{ t:rooms.table.show }}</button>
</div>
<div id="rooms-navigation-status" hidden></div>
<div id="rooms-table-wrap" hidden>
  <table class="rooms-table" id="rooms-table">
    <thead id="rooms-thead"></thead>
    <tbody id="rooms-tbody"></tbody>
  </table>
</div>
<div id="free-windows"></div>
<script src="{{ auth_ui_js }}"></script>
<script src="{{ rooms_booking_js }}"></script>
<script src="{{ rooms_report_js }}"></script>
</body>
</html>"""

# {{ t:<key> }} of the template: the text of the page language, escaped.
_TEXT_SLOT = re.compile(r"\{\{ t:([\w.]+) \}\}")

bp = Blueprint("rooms_routes", __name__)
_current_user = None
_login_required = None
_page_template = ROOMS_PAGE_TEMPLATE
_rooms_report = None
_configured = False


def configure(login_required, current_user, rooms_report, page_template=None):
    global _configured, _current_user, _login_required, _page_template, _rooms_report
    _current_user = current_user
    _login_required = login_required
    _rooms_report = rooms_report
    if page_template is not None:
        _page_template = page_template
    if _configured:
        return

    @bp.route("/api/rooms/availability")
    @_login_required
    def api_rooms_availability():
        return jsonify(_rooms_report.compute_availability(viewer=access.for_user(_current_user())))

    @bp.route("/rooms")
    @_login_required
    def rooms():
        user = _current_user()
        lang = i18n.normalize(user.get("lang"))
        page = (
            _TEXT_SLOT.sub(lambda match: html.escape(i18n.t(match.group(1), lang)), _page_template)
            .replace("{{ lang }}", lang)
            .replace("{{ current_user }}", json.dumps(user["login"]))
            .replace("{{ user_role }}", json.dumps(user["role"]))
            .replace("{{ display_name }}", json.dumps(user["display_name"]))
            .replace("{{ page_globals }}", access.page_globals(user) + i18n.page_globals(lang))
            .replace("{{ i18n_js }}", asset_url("static/i18n.js"))
            .replace("{{ nav_css }}", asset_url("static/nav.css"))
            .replace("{{ auth_ui_js }}", asset_url("static/auth_ui.js"))
            .replace("{{ rooms_booking_js }}", asset_url("static/rooms_booking.js"))
            .replace("{{ rooms_report_js }}", asset_url("static/rooms_report.js"))
        )
        response = make_response(page)
        response.headers["Cache-Control"] = "no-store"
        return response

    _configured = True
