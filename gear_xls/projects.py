"""Projects that book rooms: gear_xls/config/projects.json (not in git, like users.json).

{"projects": [{"key": "frauentreff", "name": "Frauentreff", "color": "#c2185b", "label": "Frauentreff"}]}

- key: lowercase latin letters, digits and hyphens (lesson_rules.PROJECT_KEY_PATTERN), unique;
  bookings store it, so it is never renamed;
- name: shown to people; color: the accent "#rrggbb"; label: optional short text of the
  booking badge (the name by default).

The file is read again when it changes, so an edit needs no restart. A missing file means no
projects; a broken one is logged and gives no projects, the server keeps working.
"""
import json
import logging
import os
import re
import threading

from gear_xls.lesson_rules import PROJECT_KEY_PATTERN
from gear_xls.runtime_paths import get_projects_json_path

logger = logging.getLogger(__name__)

_COLOR = re.compile(r"#[0-9a-f]{6}")
_lock = threading.Lock()
_cache = {}  # path -> ((mtime_ns, size), projects)


class ProjectsFileError(ValueError):
    """projects.json does not have the agreed form."""


def _text(item, field, index, required=True):
    value = item.get(field)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProjectsFileError(f"проект {index}: поле {field} должно быть непустой строкой")
    return value.strip()


def parse_projects(data):
    """[{key, name, color, label}] of the file content; ProjectsFileError otherwise."""
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        raise ProjectsFileError('ожидается объект {"projects": [...]}')
    projects, keys = [], set()
    for index, item in enumerate(data["projects"]):
        if not isinstance(item, dict):
            raise ProjectsFileError(f"проект {index}: ожидается объект")
        key = item.get("key")
        if not isinstance(key, str) or not PROJECT_KEY_PATTERN.fullmatch(key):
            raise ProjectsFileError(f"проект {index}: key — латиница в нижнем регистре, цифры и дефис")
        if key in keys:
            raise ProjectsFileError(f"проект {index}: key {key} повторяется")
        keys.add(key)
        name = _text(item, "name", index)
        color = _text(item, "color", index).lower()
        if not _COLOR.fullmatch(color):
            raise ProjectsFileError(f"проект {index}: color должен быть в виде #rrggbb")
        label = _text(item, "label", index, required=False) or name
        projects.append({"key": key, "name": name, "color": color, "label": label})
    return projects


def load_projects(path=None):
    """The projects of the file, [] when it is missing or broken."""
    path = path or get_projects_json_path()
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning("Projects config unreadable (%s): %s", path, exc)
        return []
    signature = (stat.st_mtime_ns, stat.st_size)
    with _lock:
        cached = _cache.get(path)
    if cached is None or cached[0] != signature:
        try:
            with open(path, encoding="utf-8") as source:
                projects = parse_projects(json.load(source))
        except (OSError, ValueError) as exc:  # JSONDecodeError and ProjectsFileError are ValueErrors
            logger.warning("Projects config ignored (%s): %s", path, exc)
            projects = []
        cached = (signature, projects)
        with _lock:
            _cache[path] = cached
    return [dict(project) for project in cached[1]]


def project_keys(projects=None):
    return {project["key"] for project in (load_projects() if projects is None else projects)}


def by_key(projects=None):
    return {project["key"]: project for project in (load_projects() if projects is None else projects)}
