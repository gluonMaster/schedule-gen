"""Content versions of the external scripts and styles of the editor pages.

A page names each file with ?v=<hash of its content>, so after an update of the code
browsers load the new file instead of a cached old one. Nothing has to be bumped by hand.
"""
import hashlib
import os

from gear_xls.runtime_paths import get_js_modules_dir, get_static_dir

_FOLDERS = {"static": get_static_dir, "js_modules": get_js_modules_dir}
_versions = {}


def asset_url(path):
    """'/static/x.js?v=<hash>' for 'static/x.js'; a missing file keeps the bare URL."""
    folder, name = path.split("/", 1)
    file_path = os.path.join(_FOLDERS[folder](), *name.split("/"))
    try:
        stat = os.stat(file_path)
    except OSError:
        return "/" + path
    key = (file_path, stat.st_mtime_ns, stat.st_size)
    version = _versions.get(key)
    if version is None:
        with open(file_path, "rb") as handle:
            version = hashlib.sha256(handle.read()).hexdigest()[:12]
        _versions[key] = version
    return f"/{path}?v={version}"
