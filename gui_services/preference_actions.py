"""GUI buttons 3 and 7.0: the loop of preferences through the database.

7.0: a fresh export of the database (gear_xls.excel_db_export) goes through the former,
unchanged steps of AppActions: .xlsm with Modul1.bas, the macro CreateSchedulePlanning,
xlsx_initial/newpref.xlsx, open it. The macro ends with a MsgBox the user closes, as before.
3: the workbook of an optimization result replaces the group lessons in the database
(gear_xls.excel_db_import); the editor pages reload by the new epoch.
"""
import getpass
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from gear_xls import excel_db_export, excel_db_import

from .file_manager import FileManager


class PreferenceActions:
    """Actions of buttons 3 (load into the database) and 7.0 (new preferences)."""

    def __init__(self, app_actions):
        self.app = app_actions
        self._busy = threading.Lock()

    # --- Button 7.0 ---------------------------------------------------------------

    def create_newpref(self):
        if not self.app._check_directory() or not self._acquire():
            return
        self.app.log_action("Новые предпочтения из базы: экспорт, .xlsm с Modul1, макрос...")
        threading.Thread(target=self._create_newpref, daemon=True).start()

    def _create_newpref(self):
        try:
            newpref, error = self.build_newpref()
        except Exception as exc:
            newpref, error = None, f"Произошла ошибка: {exc}"
        finally:
            self._busy.release()
        if error:
            self.app.log_action(f"Ошибка: {error}")
            self._show(messagebox.showerror, "Ошибка", error)
            return
        if FileManager.open_file(newpref, "newpref.xlsx"):
            self.app.log_action("Файл newpref.xlsx создан из базы и открыт.")
            self._show(messagebox.showinfo, "Успех", "Файл newpref.xlsx создан из свежего экспорта базы и открыт.")
        else:
            self._show(messagebox.showerror, "Ошибка", "Не удалось открыть созданный файл newpref.xlsx")

    def build_newpref(self):
        """(path of newpref.xlsx, None) or (None, reason); the Excel steps are those of AppActions."""
        log = self.app.log_action
        root = self.app.get_program_directory()
        log("Шаг 1: экспорт расписания из базы...")
        try:
            export = excel_db_export.export_workbook(author=getpass.getuser(), project_root=root)
        except excel_db_export.ExportError as exc:
            return None, str(exc)
        log(f"Экспорт: {os.path.basename(export.path)}, занятий {export.lessons}, "
            f"отметка {export.sync_metadata['source_base_revision']}")
        newpref = FileManager.get_file_path(root, "xlsx_initial", "newpref.xlsx")
        before = os.path.getmtime(newpref) if os.path.exists(newpref) else None
        log("Шаг 2: конвертация в .xlsm с VBA модулем...")
        xlsm = self.app._convert_xlsx_to_xlsm_with_macro(export.path)
        if not xlsm:
            return None, "Не удалось конвертировать файл в .xlsm"
        log("Шаг 3: запуск макроса CreateSchedulePlanning...")
        if not self.app._run_excel_macro(xlsm):
            return None, "Не удалось выполнить макрос CreateSchedulePlanning"
        if not os.path.exists(newpref) or os.path.getmtime(newpref) == before:
            return None, f"Файл newpref.xlsx не создан макросом: {newpref}"
        return newpref, None

    # --- Button 3 -------------------------------------------------------------------

    def load_result(self):
        if not self.app._check_directory():
            return
        path = filedialog.askopenfilename(
            title="Книга результата оптимизации (лист Schedule)",
            initialdir=FileManager.get_file_path(self.app.get_program_directory(), "visualiser"),
            filetypes=[("Excel", "*.xlsx *.xlsm"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        if not messagebox.askyesno(
                "Загрузка в базу",
                f"Заменить все групповые занятия в базе занятиями из файла «{os.path.basename(path)}»?\n\n"
                "Индивидуальные, Nachhilfe, пробные занятия и аренда не изменятся. "
                "Перед заменой создаётся страховочная копия; открытые страницы редактора перечитают данные."):
            return
        if not self._acquire():
            return
        self.app.log_action(f"Загрузка результата оптимизации в базу: {path}")
        threading.Thread(target=self._load_result, args=(path,), daemon=True).start()

    def _load_result(self, path):
        try:
            outcome = excel_db_import.load_workbook(
                path, author=getpass.getuser(), project_root=self.app.get_program_directory(),
                log=self.app.log_action)
        except Exception as exc:
            self.app.log_action(f"Ошибка: {exc}")
            self._show(messagebox.showerror, excel_db_import.TITLE, f"Произошла ошибка: {exc}")
            return
        finally:
            self._busy.release()
        if not outcome.ok:
            self._show(messagebox.showerror, outcome.title, outcome.message)
        elif outcome.warnings:
            self._show(messagebox.showwarning, outcome.title, outcome.message)
        else:
            self._show(messagebox.showinfo, outcome.title, outcome.message)

    # --- Common -------------------------------------------------------------------

    def _acquire(self):
        if self._busy.acquire(blocking=False):
            return True
        messagebox.showwarning("Подождите", "Загрузка в базу или создание предпочтений уже выполняется.")
        return False

    def _show(self, show, title, message):
        root = getattr(tk, "_default_root", None)
        if root is not None:
            try:
                root.after(0, lambda: show(title, message))
                return
            except RuntimeError:
                pass
        show(title, message)
