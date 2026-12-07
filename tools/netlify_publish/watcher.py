"""Watcher: publishes Stundenplan_Gruppen.html from OneDrive to the Netlify site after confirmation.

Modes:
  (no arguments)  scheduled run: Task Scheduler starts it every 5 minutes, the check itself
                  happens at the times of config.ini; a window opens only when OneDrive holds
                  a version that differs from the site (the "Stand" stamp is ignored);
  --manual        check now and always answer in a window (desktop shortcut);
  --check         check now and print the result: no windows, no publication;
  --draft         publish the OneDrive file as a Netlify draft deploy (its own address,
                  the site does not change) and print the address.
Log and state: %LOCALAPPDATA%\\SchedGen\\netlify_publish\\.
"""
import argparse
import ctypes
import json
import logging
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

import credential
import dialog
import netlify_api
import schedule_diff
import settings

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SchedGen" / "netlify_publish"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "watcher.log"
MUTEX_NAME = "Local\\SchedGenNetlifyPublish"
RETRY_WINDOW = timedelta(hours=1)
VERIFY_ATTEMPTS, VERIFY_DELAY = 8, 5
LOG = logging.getLogger("netlify_publish")


class CheckError(Exception):
    def __init__(self, message, transient):
        super().__init__(message)
        self.transient = transient   # network trouble: only logged, never a window


def setup_logging():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=500_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)


def load_state():
    try:
        return json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    os.replace(temp, STATE_FILE)


def single_instance():
    """A handle that keeps the named mutex, or None when another window is already open."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
        return None
    return handle


def fetch(url):
    separator = "&" if "?" in url else "?"
    req = urllib.request.Request(f"{url}{separator}nocache={int(time.time())}", headers={
        "Cache-Control": "no-cache", "Pragma": "no-cache", "User-Agent": netlify_api.USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def read_source(cfg):
    try:
        content = cfg.source_file.read_bytes()
    except OSError as exc:
        raise CheckError(f"Не удалось прочитать файл расписания:\n{cfg.source_file}\n{exc}",
                         transient=False) from None
    problems = schedule_diff.validate(content.decode("utf-8", "replace"))
    if problems:
        raise CheckError("Файл расписания в OneDrive нельзя публиковать: " + "; ".join(problems)
                         + f"\n{cfg.source_file}", transient=False)
    return content


def check(cfg):
    """(OneDrive file bytes, Comparison with the site)."""
    content = read_source(cfg)
    try:
        live = fetch(cfg.site_url)
    except OSError as exc:
        raise CheckError(f"Сайт {cfg.site_url} недоступен: {exc}", transient=True) from None
    return content, schedule_diff.compare(live.decode("utf-8", "replace"),
                                          content.decode("utf-8", "replace"))


def verify(url, content):
    expected = schedule_diff.content_key(content.decode("utf-8", "replace"))
    for _ in range(VERIFY_ATTEMPTS):
        try:
            if schedule_diff.content_key(fetch(url).decode("utf-8", "replace")) == expected:
                return
        except OSError as exc:
            LOG.warning("Проверка %s: %s", url, exc)
        time.sleep(VERIFY_DELAY)
    raise netlify_api.NetlifyError(
        f"Netlify принял файл, но {url} пока отдаёт другую версию. Проверьте сайт вручную.")


def publish(cfg, content, stand, draft):
    """Publish `content`; returns (message, url). Raises netlify_api.NetlifyError."""
    try:
        token = credential.read_token(cfg.credential)
        if not token:
            raise netlify_api.NetlifyError(
                f"Токен Netlify не найден в Диспетчере учётных данных (запись {cfg.credential}).")
        title = f"Stundenplan, Stand {stand}" + (" (Probe)" if draft else "")
        deploy = netlify_api.deploy_index(cfg.site_id, cfg.host, token, content, draft, title, LOG)
        if deploy is None:
            LOG.info("Сайт уже отдаёт этот файл, публиковать нечего")
            return "Сайт уже показывает этот файл, публиковать нечего.", cfg.site_url
        url = (deploy.get("deploy_ssl_url") or deploy.get("deploy_url")) if draft else cfg.site_url
        verify(url, content)
    except Exception:
        LOG.exception("Публикация не удалась (draft=%s)", draft)
        raise
    LOG.info("Опубликовано (draft=%s): Stand %s, деплой %s, %s", draft, stand, deploy["id"], url)
    if draft:
        return f"Пробная версия готова: Stand {stand}. Её адрес проверен, рабочий сайт не менялся.", url
    return f"Опубликовано: Stand {stand}. Сайт проверен, он показывает новую версию.", url


def handle(cfg, state, content, result, manual):
    if result.same:
        LOG.info("Сайт актуален (Stand сайта %s, OneDrive %s)", result.live_stand, result.local_stand)
        if manual:
            dialog.show_info(f"Сайт показывает актуальную версию расписания.\n\n"
                             f"На сайте: Stand {result.live_stand}\nВ OneDrive: Stand {result.local_stand}")
        return 0
    if not manual and state.get("skipped_key") == result.key:
        LOG.info("Изменения есть, но эта версия пропущена (Stand %s)", result.local_stand)
        return 0
    LOG.info("Есть изменения: сайт Stand %s, OneDrive Stand %s", result.live_stand, result.local_stand)
    choice = dialog.ask_publish(result, lambda: publish(cfg, content, result.local_stand, False),
                                cfg.source_file)
    LOG.info("Ответ: %s", choice)
    if choice == "skip":
        state["skipped_key"] = result.key
    elif choice == "published":
        state.pop("skipped_key", None)
    save_state(state)
    return 0


def run_scheduled(cfg, state):
    now = datetime.now()
    slot = settings.latest_slot(cfg.check_times, now)
    if slot is None:
        return 0
    slot_text = slot.isoformat(timespec="minutes")
    if state.get("done_slot", "") >= slot_text:
        return 0
    try:
        content, result = check(cfg)
    except CheckError as exc:
        if state.get("retry_slot") != slot_text:
            state.update(retry_slot=slot_text, retry_since=now.isoformat(timespec="seconds"))
            save_state(state)
        if now - datetime.fromisoformat(state["retry_since"]) < RETRY_WINDOW:
            LOG.warning("Проверка %s не удалась, повторю позже: %s", slot_text, exc)
            return 1
        LOG.error("Проверка %s не удалась за час попыток: %s", slot_text, exc)
        state["done_slot"] = slot_text
        save_state(state)
        if not exc.transient:
            dialog.show_error(str(exc))
        return 1
    state["done_slot"] = slot_text
    save_state(state)
    return handle(cfg, state, content, result, manual=False)


def config_error(exc, mode, state):
    LOG.error("Настройки: %s", exc)
    message = f"Сторож публикации расписания не запущен: {exc}\n{settings.CONFIG_FILE}"
    if mode in ("check", "draft"):
        print(message)
        return 1
    try:
        stamp = str(settings.CONFIG_FILE.stat().st_mtime)
    except OSError:
        stamp = "missing"
    if mode == "manual" or state.get("config_error_for") != stamp:
        state["config_error_for"] = stamp
        save_state(state)
        dialog.show_error(message)
    return 1


def print_check(cfg):
    try:
        _, result = check(cfg)
    except CheckError as exc:
        print(f"Ошибка: {exc}")
        return 1
    print(f"Сайт: Stand {result.live_stand}; OneDrive: Stand {result.local_stand}")
    print("Версии совпадают (без учёта Stand)." if result.same else "Есть изменения:")
    for line in result.lines + result.warnings:
        print(line)
    return 0 if result.same else 10


def print_draft(cfg):
    try:
        content = read_source(cfg)
        message, url = publish(cfg, content, schedule_diff.stand(content.decode("utf-8", "replace")), True)
    except (CheckError, netlify_api.NetlifyError) as exc:
        print(f"Ошибка: {exc}")
        return 1
    print(message)
    print(url)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    for flag in ("manual", "check", "draft"):
        group.add_argument(f"--{flag}", action="store_true")
    args = parser.parse_args(argv)
    mode = "manual" if args.manual else "check" if args.check else "draft" if args.draft else "scheduled"
    setup_logging()
    state = load_state()
    try:
        cfg = settings.load()
    except settings.ConfigError as exc:
        return config_error(exc, mode, state)
    if mode == "check":
        return print_check(cfg)
    if mode == "draft":
        return print_draft(cfg)
    mutex = single_instance()
    if mutex is None:
        LOG.info("Окно сторожа уже открыто (%s)", mode)
        if mode == "manual":
            dialog.show_info("Окно публикации расписания уже открыто: найдите его на панели задач.")
        return 0
    try:
        if mode == "manual":
            try:
                content, result = check(cfg)
            except CheckError as exc:
                LOG.error("Ручная проверка не удалась: %s", exc)
                dialog.show_error(str(exc))
                return 1
            return handle(cfg, state, content, result, manual=True)
        return run_scheduled(cfg, state)
    except Exception:
        LOG.exception("Сбой сторожа (%s)", mode)
        raise


if __name__ == "__main__":
    sys.exit(main())
