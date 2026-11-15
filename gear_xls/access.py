"""What the logged-in user may change and see: the role and the projects of the session.

The layer of a record is its lesson type; the layer of a project booking is the type and its
project. The repository checks a write with Access.permits for the stored and for the new state
(gear_xls.storage.repository); the API shapes its answers with the view_* methods: the roles of
lesson_rules.HIDE_STUDENTS_ROLES get no names of pupils (the students of
lesson_rules.STUDENT_NAME_TYPES and the groups catalog, which holds such names too).
"""
import json
from dataclasses import dataclass

from gear_xls import lesson_rules, projects


@dataclass(frozen=True)
class Access:
    role: str | None
    types: frozenset = frozenset()
    # Projects whose bookings the user may change; None: every project.
    projects: frozenset | None = frozenset()
    hide_students: bool = False

    @property
    def can_edit(self):
        """The user may change something: a type other than project, or bookings of a project."""
        if self.types - {"project"}:
            return True
        return "project" in self.types and (self.projects is None or bool(self.projects))

    def permits(self, record):
        kind = record.get("lesson_type")
        if kind not in self.types:
            return False
        return kind != "project" or self.projects is None or record.get("project") in self.projects

    # --- What the user is shown -------------------------------------------------------

    def view_lesson(self, lesson):
        if not self.hide_students or lesson.get("lesson_type") not in lesson_rules.STUDENT_NAME_TYPES:
            return lesson
        return {**lesson, "students": "", "students_hidden": True}

    def view_lessons(self, lessons):
        return [self.view_lesson(lesson) for lesson in lessons]

    def view_current(self, current):
        """The record or the column lessons of a refusal."""
        if isinstance(current, list):
            return self.view_lessons(current)
        return self.view_lesson(current) if isinstance(current, dict) else current

    def view_catalog(self, catalog):
        if not self.hide_students or catalog is None:
            return catalog
        return {**catalog, "groups": []}

    def view_payload(self, payload):
        """A copy of a schedule answer (snapshot or feed) with lessons and catalog as shown."""
        if not self.hide_students:
            return payload
        shown = dict(payload)
        if shown.get("lessons") is not None:
            shown["lessons"] = self.view_lessons(shown["lessons"])
        if shown.get("catalog") is not None:
            shown["catalog"] = self.view_catalog(shown["catalog"])
        return shown

    def client_info(self):
        """window.SCHEDGEN_ACCESS of the pages: the browser shows the controls of these rights;
        the server decides."""
        return {
            "role": self.role,
            "types": sorted(self.types),
            "projects": "*" if self.projects is None else sorted(self.projects),
            "can_edit": self.can_edit,
            "hide_students": self.hide_students,
        }


def for_user(user):
    """The Access of a current_user() dict; viewer and unknown roles change nothing."""
    user = user or {}
    role = user.get("role")
    types = frozenset(lesson_rules.ROLE_ALLOWED_TYPES.get(role, frozenset()))
    if "project" not in types:
        scope = frozenset()
    elif role in lesson_rules.ALL_PROJECTS_ROLES:
        scope = None
    else:
        scope = frozenset(key for key in (user.get("projects") or []) if isinstance(key, str))
    return Access(role, types, scope, role in lesson_rules.HIDE_STUDENTS_ROLES)


def session_projects(user_record):
    """The projects list of a users.json record, as the session keeps it."""
    value = (user_record or {}).get("projects")
    return [key for key in value if isinstance(key, str)] if isinstance(value, list) else []


def _script_json(value):
    # "<" never reaches the HTML parser, so the data cannot close the script element.
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def page_globals(user):
    """The window.* assignments both pages need: the project list and the user's rights."""
    return (
        f"  window.SCHEDGEN_PROJECTS = {_script_json(projects.load_projects())};\n"
        f"  window.SCHEDGEN_ACCESS = {_script_json(for_user(user).client_info())};\n"
    )
