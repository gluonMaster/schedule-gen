"""Settings of the publication watcher: config.ini next to this file.

The file is read on every start, so edits take effect without reinstalling anything.
"""
import configparser
import os
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlparse

CONFIG_FILE = Path(__file__).resolve().parent / "config.ini"
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ConfigError(Exception):
    pass


@dataclass
class Settings:
    source_file: Path
    site_url: str
    site_id: str
    credential: str
    check_times: list   # datetime.time, sorted; empty = manual runs only

    @property
    def host(self):
        return urlparse(self.site_url).hostname


def parse_times(text):
    times = set()
    for part in re.split(r"[,;\s]+", text or ""):
        if not part:
            continue
        match = TIME_RE.match(part)
        if not match:
            raise ConfigError(f"неверное время проверки «{part}»: нужно ЧЧ:ММ, например 12:45")
        times.add(time(int(match.group(1)), int(match.group(2))))
    return sorted(times)


def load(path=CONFIG_FILE):
    if not path.exists():
        raise ConfigError(f"нет файла настроек {path}: скопируйте config.example.ini в config.ini")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8-sig")
    except (configparser.Error, UnicodeDecodeError) as exc:
        raise ConfigError(f"ошибка в {path.name}: {exc}") from None

    def value(section, key):
        text = parser.get(section, key, fallback="").strip()
        if not text:
            raise ConfigError(f"в {path.name} не задано: [{section}] {key}")
        return text

    return Settings(
        source_file=Path(os.path.expandvars(value("source", "file"))),
        site_url=value("netlify", "site_url"),
        site_id=value("netlify", "site_id"),
        credential=value("netlify", "credential"),
        check_times=parse_times(parser.get("schedule", "check_times", fallback="")),
    )


def latest_slot(times, now):
    """The most recent scheduled check moment not later than `now`, or None without times."""
    if not times:
        return None
    candidates = [datetime.combine(now.date() - timedelta(days=days), moment)
                  for days in (0, 1) for moment in times]
    return max(c for c in candidates if c <= now)
