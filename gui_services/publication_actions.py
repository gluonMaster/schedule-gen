"""GUI buttons 4, 4.2, 7 and 8: preview, the HTML, publication and TV visualiser from the database.

The steps are gear_xls.publication.run, the same as the CLI publish_from_db.py; this module
only runs them off the Tk thread, sends the visualiser output to the log and shows the result.
Button 4.2 opens the HTML of the last run: one, or both of publication_html.two_files.
"""
import getpass
import os
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox

from gear_xls import publication

from .file_manager import FileManager


class PublicationActions:
    """Actions of buttons 4 (preview), 7 (publication) and 8 (TV)."""

    STARTED = {
        publication.PUBLISH: "Публикация из базы...",
        publication.PREVIEW: "Предпросмотр из базы (без копирования в OneDrive)...",
        publication.TV: "TV-визуализатор из базы...",
    }

    def __init__(self, app_actions):
        self.app = app_actions
        self._busy = threading.Lock()

    def publish(self):
        self._start(publication.PUBLISH)

    def preview(self):
        self._start(publication.PREVIEW)

    def run_tv(self):
        self._start(publication.TV)

    def open_html(self):
        """Button 4.2: the HTML in visualiser/, both in the two-file mode of config.json."""
        if not self.app._check_directory():
            return
        root = self.app.get_program_directory()
        try:
            settings = publication.read_html_settings(root)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Ошибка", f"config.json не прочитан: {exc}")
            return
        for name in publication.html_files(settings):
            path = os.path.join(root, "visualiser", name)
            if FileManager.open_web_file(path, "HTML-визуализацию"):
                self.app.log_action(f"Открыт файл: {path}")

    def _start(self, mode):
        if not self.app._check_directory():
            return
        # The runs share the snapshot and output files: one at a time.
        if not self._busy.acquire(blocking=False):
            messagebox.showwarning("Подождите", "Публикация или визуализация уже выполняется.")
            return
        self.app.log_action(self.STARTED[mode])
        threading.Thread(target=self._run, args=(mode,), daemon=True).start()

    def _run(self, mode):
        try:
            outcome = publication.run(
                mode,
                author=getpass.getuser(),
                lesson_type_filter=self.app.lesson_type_filter,
                project_root=self.app.get_program_directory(),
                run_command=self._run_command,
                log=self.app.log_action,
            )
        except Exception as exc:
            self.app.log_action(f"Ошибка: {exc}")
            outcome = publication.Outcome(False, "Ошибка", f"Произошла ошибка: {exc}")
        finally:
            self._busy.release()
        self._show(outcome)

    def _run_command(self, argv, cwd):
        """The visualiser runs like before: python of PATH, output into the log."""
        command = subprocess.list2cmdline(["python", *argv])
        process, reader_thread = self.app.process_manager.execute_command_capture(
            [command], cwd, self.app.log_action)
        if not process:
            self.app.log_action("Не удалось запустить визуализатор")
            return 1
        process.wait()
        if reader_thread:
            reader_thread.join(timeout=10)
        return process.returncode

    def _show(self, outcome):
        show = messagebox.showinfo if outcome.ok else messagebox.showerror
        if outcome.ok and outcome.warnings:
            show = messagebox.showwarning
        root = getattr(tk, "_default_root", None)
        if root is not None:
            try:
                root.after(0, lambda: show(outcome.title, outcome.message))
                return
            except RuntimeError:
                pass
        show(outcome.title, outcome.message)
