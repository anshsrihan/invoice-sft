"""Desktop applet UI (tkinter) for Invoice Studio."""

from __future__ import annotations

import atexit
import signal
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from launcher import (
    STATE_PROBLEM,
    STATE_RUNNING,
    STATE_STARTING,
    STATE_STOPPED,
    AppletController,
    acquire_instance_lock,
    build_runtime_env,
    get_backup_dir,
    get_company_name,
    get_last_backup_label,
    load_prefs,
    open_browser,
    open_folder,
    open_log_folder,
    release_instance_lock,
    run_backup_now,
    save_prefs,
    setup_logging,
)


STATUS_COLORS = {
    STATE_STOPPED: "#94a3b8",
    STATE_STARTING: "#f59e0b",
    STATE_RUNNING: "#16a34a",
    STATE_PROBLEM: "#dc2626",
}

STATUS_LABELS = {
    STATE_STOPPED: "Stopped",
    STATE_STARTING: "Starting...",
    STATE_RUNNING: "Running",
    STATE_PROBLEM: "Problem",
}


class InvoiceApplet:
    def __init__(self, root: tk.Tk, controller: AppletController) -> None:
        self.root = root
        self.controller = controller
        self.prefs = load_prefs()
        self._busy = False
        self._spinner_tick = 0
        self._quitting = False

        self.root.title("Invoice Studio")
        self.root.geometry("360x260")
        self.root.resizable(False, False)

        # Center on screen
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"360x260+{(sw - 360) // 2}+{(sh - 260) // 3}")

        self._build_ui()
        self._bind_mac_events()

        self.controller.on_state_change = self._schedule_state_refresh
        initial_state = self.controller.detect_initial_state()
        self._refresh_ui(initial_state, self.controller.error_message)
        self._refresh_footer()

        if initial_state == STATE_STOPPED and self.prefs.get("auto_start", True):
            self._on_start_clicked()

        self.root.after(2000, self._poll_loop)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=(16, 14, 16, 10))
        outer.pack(fill="both", expand=True)

        # Status row
        status_row = ttk.Frame(outer)
        status_row.pack(fill="x", pady=(0, 10))

        self.status_canvas = tk.Canvas(
            status_row, width=14, height=14, highlightthickness=0, bd=0
        )
        self.status_canvas.pack(side="left", padx=(0, 8))
        self.status_dot = self.status_canvas.create_oval(2, 2, 12, 12, fill="#94a3b8", outline="")

        self.status_label = ttk.Label(
            status_row, text="Stopped", font=("SF Pro Text", 14, "bold")
        )
        self.status_label.pack(side="left")

        # Primary + Stop buttons
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(0, 8))

        self.primary_btn = ttk.Button(
            btn_row, text="Start Invoice Studio", command=self._on_primary_clicked
        )
        self.primary_btn.pack(side="left", fill="x", expand=True, ipady=6)

        self.stop_btn = ttk.Button(
            btn_row, text="Stop", width=7, command=self._on_stop_clicked, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=(8, 0), ipady=6)

        # Auto-start checkbox
        self.auto_start_var = tk.BooleanVar(value=bool(self.prefs.get("auto_start", True)))
        self.auto_start_chk = ttk.Checkbutton(
            outer,
            text="Start automatically when I open this",
            variable=self.auto_start_var,
            command=self._on_toggle_auto_start,
        )
        self.auto_start_chk.pack(anchor="w", pady=(0, 8))

        # Inline message area
        self.message_var = tk.StringVar(value="")
        self.message_label = tk.Label(
            outer,
            textvariable=self.message_var,
            wraplength=326,
            justify="left",
            anchor="nw",
            fg="#b91c1c",
            font=("SF Pro Text", 11),
            height=4,
        )
        self.message_label.pack(fill="both", expand=True, pady=(0, 6))

        # Small utility links
        links_row = ttk.Frame(outer)
        links_row.pack(fill="x", pady=(0, 6))

        self._make_link(links_row, "Backup now", self._on_backup_now).pack(side="left")
        ttk.Label(links_row, text="  ·  ", foreground="#94a3b8").pack(side="left")
        self._make_link(links_row, "Open backups folder", self._on_open_backups).pack(side="left")
        ttk.Label(links_row, text="  ·  ", foreground="#94a3b8").pack(side="left")
        self._make_link(links_row, "Open logs", open_log_folder).pack(side="left")

        # Footer
        ttk.Separator(outer, orient="horizontal").pack(fill="x", pady=(0, 6))
        footer = ttk.Frame(outer)
        footer.pack(fill="x")

        self.company_var = tk.StringVar(value="Invoice Studio")
        self.backup_var = tk.StringVar(value="Last backup: never")
        ttk.Label(
            footer, textvariable=self.company_var, font=("SF Pro Text", 10), foreground="#64748b"
        ).pack(side="left")
        ttk.Label(
            footer, textvariable=self.backup_var, font=("SF Pro Text", 10), foreground="#64748b"
        ).pack(side="right")

    def _make_link(self, parent: ttk.Frame, text: str, command) -> tk.Label:
        lbl = tk.Label(
            parent,
            text=text,
            fg="#0f766e",
            cursor="pointinghand",
            font=("SF Pro Text", 11, "underline"),
        )
        lbl.bind("<Button-1>", lambda _e: command())
        return lbl

    def _bind_mac_events(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        try:
            self.root.createcommand("::tk::mac::ReopenApplication", self._reopen_window)
            self.root.createcommand("::tk::mac::Quit", self._quit_app)
        except tk.TclError:
            pass

    def _reopen_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _schedule_state_refresh(self, state: str, message: str) -> None:
        if not self._quitting:
            self.root.after(0, lambda: self._refresh_ui(state, message))

    def _refresh_ui(self, state: str, message: str = "") -> None:
        color = STATUS_COLORS.get(state, "#94a3b8")
        self.status_canvas.itemconfig(self.status_dot, fill=color)
        self.status_label.config(text=STATUS_LABELS.get(state, state))

        if state == STATE_STOPPED:
            self.primary_btn.config(text="Start Invoice Studio", state="normal")
            self.stop_btn.config(state="disabled")
            self.message_label.config(fg="#475569")
            self.message_var.set(message)
        elif state == STATE_STARTING:
            dots = "." * ((self._spinner_tick % 3) + 1)
            self.primary_btn.config(text=f"Starting{dots}", state="disabled")
            self.stop_btn.config(state="disabled")
            self.message_label.config(fg="#475569")
            self.message_var.set("")
        elif state == STATE_RUNNING:
            self.primary_btn.config(text="Open Invoice Studio", state="normal")
            self.stop_btn.config(state="normal")
            self.message_label.config(fg="#0f766e")
            if message:
                self.message_var.set(message)
            else:
                self.message_var.set("")
            self._refresh_footer()
        elif state == STATE_PROBLEM:
            self.primary_btn.config(text="Restart", state="normal")
            self.stop_btn.config(state="disabled")
            self.message_label.config(fg="#b91c1c")
            self.message_var.set(message or "Something went wrong. Click Restart or Open logs.")

    def _refresh_footer(self) -> None:
        pdir = self.controller.project_dir
        if pdir is None:
            return
        self.company_var.set(get_company_name(pdir)[:24])
        self.backup_var.set(get_last_backup_label(pdir))

    def _on_toggle_auto_start(self) -> None:
        self.prefs["auto_start"] = bool(self.auto_start_var.get())
        save_prefs(self.prefs)

    def _on_primary_clicked(self) -> None:
        state = self.controller.state
        if state == STATE_RUNNING:
            open_browser(self.controller.port)
        elif state in (STATE_STOPPED, STATE_PROBLEM):
            self._on_start_clicked()

    def _on_start_clicked(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._spinner_tick = 0
        self._tick_spinner()

        def _worker() -> None:
            try:
                ok = self.controller.start_server()
                if ok:
                    open_browser(self.controller.port)
            finally:
                self._busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _tick_spinner(self) -> None:
        if self.controller.state == STATE_STARTING and not self._quitting:
            self._spinner_tick += 1
            dots = "." * ((self._spinner_tick % 3) + 1)
            self.primary_btn.config(text=f"Starting{dots}")
            self.root.after(400, self._tick_spinner)

    def _on_stop_clicked(self) -> None:
        if self._busy:
            return
        self._busy = True
        self.stop_btn.config(state="disabled")
        self.primary_btn.config(state="disabled")

        def _worker() -> None:
            try:
                self.controller.stop_server()
            finally:
                self._busy = False
                if not self._quitting:
                    self.root.after(0, self._refresh_footer)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_backup_now(self) -> None:
        pdir = self.controller.project_dir
        if pdir is None:
            return
        self.message_label.config(fg="#475569")
        self.message_var.set("Creating verified backup...")

        def _worker() -> None:
            ok, info = run_backup_now(pdir, self.controller.python_exe)
            def _done() -> None:
                self._refresh_footer()
                if ok:
                    self.message_label.config(fg="#0f766e")
                    self.message_var.set(f"Backup saved: {info}")
                else:
                    self.message_label.config(fg="#b91c1c")
                    self.message_var.set(f"Backup failed: {info}")
            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_open_backups(self) -> None:
        pdir = self.controller.project_dir
        if pdir is not None:
            open_folder(get_backup_dir(pdir))

    def _poll_loop(self) -> None:
        if self._quitting:
            return
        if self.controller.state == STATE_RUNNING and not self._busy:
            threading.Thread(target=self.controller.poll_health, daemon=True).start()
        self.root.after(2000, self._poll_loop)

    def _on_close_window(self) -> None:
        if self.controller.state == STATE_RUNNING:
            self._show_close_confirm()
        else:
            self._quit_app()

    def _show_close_confirm(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Invoice Studio")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame, text="Stop Invoice Studio now?", font=("SF Pro Text", 13, "bold")
        ).pack(anchor="w", pady=(0, 6))
        ttk.Label(
            frame,
            text="If you keep it running, you can reopen this window from the Dock.",
            wraplength=260,
        ).pack(anchor="w", pady=(0, 14))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")

        def _keep() -> None:
            dialog.destroy()
            self.root.withdraw()

        def _stop_and_quit() -> None:
            dialog.destroy()
            self._quit_app()

        ttk.Button(btns, text="Keep running", command=_keep).pack(side="left", expand=True, fill="x")
        ttk.Button(btns, text="Stop", command=_stop_and_quit).pack(
            side="left", expand=True, fill="x", padx=(8, 0)
        )

        dialog.update_idletasks()
        x = self.root.winfo_x() + (360 - dialog.winfo_width()) // 2
        y = self.root.winfo_y() + (260 - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.controller.stop_server()
        try:
            self.root.quit()
            self.root.destroy()
        except tk.TclError:
            pass


def main() -> int:
    import os
    os.environ.update(build_runtime_env())
    logger = setup_logging()
    lock_handle = acquire_instance_lock()
    if lock_handle is None:
        logger.info("Another Invoice Studio applet instance is already running; exiting.")
        return 0

    launcher_dir = Path(__file__).resolve().parent
    config_path = launcher_dir / "config.json"
    if not config_path.exists():
        config_path = launcher_dir / "config.example.json"
    controller = AppletController(config_path, logger=logger)

    def _cleanup() -> None:
        controller.stop_server()
        release_instance_lock(lock_handle)

    atexit.register(_cleanup)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

    root = tk.Tk()
    InvoiceApplet(root, controller)
    root.mainloop()
    _cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
