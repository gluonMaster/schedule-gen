"""Windows of the publication watcher (tkinter)."""
import ctypes
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox

TITLE = "Расписание на сайте"
FONT = ("Segoe UI", 10)
RED, GREEN = "#b00020", "#1b5e20"


def _dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def _message(kind, text):
    _dpi_aware()
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    getattr(messagebox, kind)(TITLE, text, parent=root)
    root.destroy()


def show_info(text):
    _message("showinfo", text)


def show_error(text):
    _message("showerror", text)


def ask_publish(result, publish, source_file):
    """Window with the changes. `publish()` returns (message, url) or raises.

    Returns "published", "skip" or "later"."""
    _dpi_aware()
    root = tk.Tk()
    root.title(TITLE)
    outcome = {"choice": "later"}
    pad = {"padx": 14, "pady": 3}

    tk.Label(root, text="В OneDrive новая версия расписания",
             font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=14, pady=(14, 4))
    tk.Label(root, text=f"На сайте:\tStand {result.live_stand}\nВ OneDrive:\tStand {result.local_stand}",
             justify="left", font=FONT).pack(anchor="w", **pad)

    frame = tk.Frame(root)
    frame.pack(fill="both", expand=True, padx=14, pady=6)
    text = tk.Text(frame, width=96, height=16, wrap="word", font=FONT, relief="solid", borderwidth=1,
                   padx=8, pady=6)
    scroll = tk.Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.insert("1.0", "\n".join(result.lines) or "Страница отличается, подробностей нет.")
    text.configure(state="disabled")

    for warning in result.warnings:
        tk.Label(root, text=warning, fg=RED, font=FONT + ("bold",), wraplength=760,
                 justify="left").pack(anchor="w", **pad)
    status = tk.Label(root, text="", font=FONT, wraplength=760, justify="left")
    status.pack(anchor="w", **pad)
    bar = tk.Frame(root)
    bar.pack(fill="x", padx=14, pady=(6, 14))

    def add_button(label, command):
        button = tk.Button(bar, text=label, command=command, font=FONT, padx=10, pady=2)
        button.pack(side="left", padx=(0, 8))
        return button

    def finish(choice):
        outcome["choice"] = choice
        root.destroy()

    def do_publish():
        for button in actions:
            button.configure(state="disabled")
        status.configure(text="Публикую…", fg="black")
        box = {}

        def work():
            try:
                box["ok"] = publish()
            except Exception as exc:   # shown in the window; the caller logs it
                box["error"] = str(exc) or exc.__class__.__name__

        worker = threading.Thread(target=work, daemon=True)
        worker.start()

        def poll():
            if worker.is_alive():
                root.after(300, poll)
                return
            if "error" in box:
                status.configure(text="Не опубликовано: " + box["error"], fg=RED)
                for button in actions:
                    button.configure(state="normal")
                return
            message, url = box["ok"]
            outcome["choice"] = "published"
            status.configure(text=message, fg=GREEN)
            for button in actions:
                button.pack_forget()
            add_button("Открыть сайт", lambda: webbrowser.open(url))
            add_button("Закрыть", root.destroy)

        poll()

    actions = [
        add_button("Опубликовать", do_publish),
        add_button("Посмотреть файл", lambda: webbrowser.open(source_file.as_uri())),
        add_button("Не сейчас", lambda: finish("later")),
        add_button("Пропустить эту версию", lambda: finish("skip")),
    ]
    root.protocol("WM_DELETE_WINDOW", lambda: finish(outcome["choice"]))

    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
    y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
    root.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    root.attributes("-topmost", True)
    root.after(1500, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()
    return outcome["choice"]
