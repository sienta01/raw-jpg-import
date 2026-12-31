"""Small reusable Tk pieces: a scrollable frame, enable/disable helpers, opening files."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk

ERROR_FG = "#b00020"
WARN_FG = "#8a5a00"
MUTED_FG = "#666666"
OK_FG = "#1b6e20"


def _tk_version(text: str) -> tuple[int, int]:
    m = re.match(r"(\d+)\.(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def wheel_sequences(windowing: str, tk_version: str) -> tuple[str, ...]:
    """The events the mouse wheel and the touchpad send.

    X11 has buttons 4 and 5 before Tk 8.7 (TIP 474). On macOS and Windows a touchpad sends
    its own event from Tk 9.0 on, and no wheel events any more (TIP 684).
    """
    version = _tk_version(tk_version)
    if windowing == "x11":
        return ("<Button-4>", "<Button-5>") if version < (8, 7) else ("<MouseWheel>",)
    if version >= (9, 0):
        return ("<MouseWheel>", "<TouchpadScroll>")
    return ("<MouseWheel>",)


def wheel_steps(delta: int, windowing: str, tk_version: str) -> int:
    """Steps to scroll down for a wheel event's ``delta`` (negative: up).

    The delta is 120 per step, except on macOS before Tk 8.7, where it is the steps (TIP 474).
    """
    if windowing == "aqua" and _tk_version(tk_version) < (8, 7):
        return -delta
    return -int(delta / 120) or (-1 if delta > 0 else 1)


def touchpad_dy(delta: int) -> int:
    """The vertical pixels in a touchpad event: the signed low 16 bits (sideways is above)."""
    dy = delta & 0xFFFF
    return dy if dy < 0x8000 else dy - 0x10000


def _wheel_env(widget: tk.Misc) -> tuple[str, str]:
    """``(windowing system, Tk version)`` of the running Tk."""
    try:
        return (str(widget.tk.call("tk", "windowingsystem")),
                str(widget.tk.call("package", "provide", "Tk")))
    except tk.TclError:
        return ("x11" if sys.platform.startswith("linux") else "", "")


class WheelScroller:
    """Scrolls ``canvas`` with the mouse wheel or touchpad while the pointer is over ``area``.

    The events are bound only while the pointer is over the area, so other scrolling widgets
    keep working. One wheel step moves ``units`` canvas units; a touchpad moves by pixels.
    """

    def __init__(self, area: tk.Misc, canvas: tk.Canvas, units: int = 1) -> None:
        self.canvas = canvas
        self.units = units
        self._env = _wheel_env(canvas)
        handlers = {"<MouseWheel>": self._on_wheel, "<TouchpadScroll>": self._on_touchpad,
                    "<Button-4>": self._on_button, "<Button-5>": self._on_button}
        self._handlers = {seq: handlers[seq] for seq in wheel_sequences(*self._env)}
        area.bind("<Enter>", self._start)
        area.bind("<Leave>", self._stop)

    def _start(self, _event: tk.Event) -> None:
        for seq, handler in self._handlers.items():
            self.canvas.bind_all(seq, handler)

    def _stop(self, _event: tk.Event) -> None:
        self.stop()

    def stop(self) -> None:
        for seq in self._handlers:
            self.canvas.unbind_all(seq)

    def can_scroll(self) -> bool:
        first, last = self.canvas.yview()
        return not (first <= 0.0 and last >= 1.0)

    def _on_wheel(self, event: tk.Event) -> None:
        if self.can_scroll():
            self.canvas.yview_scroll(wheel_steps(event.delta, *self._env) * self.units, "units")

    def _on_button(self, event: tk.Event) -> None:
        if self.can_scroll():
            self.canvas.yview_scroll((-1 if event.num == 4 else 1) * self.units, "units")

    def _on_touchpad(self, event: tk.Event) -> None:
        dy = touchpad_dy(event.delta)
        if not dy or not self.can_scroll():
            return
        region = self.canvas.tk.splitlist(self.canvas.cget("scrollregion"))
        top, bottom = float(region[1]), float(region[3])
        self.canvas.yview_moveto((self.canvas.canvasy(0) - dy - top) / (bottom - top))


class ScrollableFrame(ttk.Frame):
    """A vertically scrolling area: put widgets into ``.inner``."""

    def __init__(self, master: tk.Misc, **kw: object) -> None:
        super().__init__(master, **kw)  # type: ignore[arg-type]
        self.on_scroll: Callable[[], None] | None = None   # the visible part moved or resized
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_yscroll)
        self.inner = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.wheel = WheelScroller(self, self.canvas)
        self._apply_background()

    def _apply_background(self) -> None:
        try:
            bg = ttk.Style(self).lookup("TFrame", "background") or None
        except tk.TclError:
            bg = None
        if bg:
            self.canvas.configure(background=bg)

    def _on_yscroll(self, first: str, last: str) -> None:
        self.vbar.set(first, last)
        if self.on_scroll is not None:
            self.on_scroll()

    def _on_inner(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        if self.on_scroll is not None:
            self.on_scroll()

    def scroll_top(self) -> None:
        self.canvas.yview_moveto(0)


def set_state(widget: tk.Misc, enabled: bool) -> None:
    """Enable or disable a widget. ttk's "readonly" flag is separate, so it survives."""
    try:
        if isinstance(widget, ttk.Widget):
            widget.state(["!disabled"] if enabled else ["disabled"])
        else:
            widget.configure(state="normal" if enabled else "disabled")  # type: ignore
    except tk.TclError:
        pass


def child_env() -> dict[str, str] | None:
    """The environment for a program the app starts (None: inherit ours unchanged).

    The standalone Linux app (PyInstaller) puts its bundled libraries first on
    LD_LIBRARY_PATH (the original is kept in LD_LIBRARY_PATH_ORIG) and points TCL_LIBRARY /
    TK_LIBRARY into the bundle. A file manager or editor started with that environment loads
    the bundled libraries instead of the system's and may fail to start.
    """
    if not getattr(sys, "frozen", False) or not sys.platform.startswith("linux"):
        return None
    env = dict(os.environ)
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    bundle = getattr(sys, "_MEIPASS", None)
    for var in ("TCL_LIBRARY", "TK_LIBRARY"):
        if bundle and env.get(var, "").startswith(os.fspath(bundle)):
            del env[var]
    return env


def open_path(path: Path | str) -> None:
    """Open a folder or file with the system's default application. Raises OSError."""
    p = os.fspath(path)
    if sys.platform == "win32":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p], env=child_env())


def open_text_file(path: Path | str) -> None:
    """Open a text file for editing; falls back to Notepad when Windows has no app for it."""
    try:
        open_path(path)
    except OSError:
        if sys.platform != "win32":
            raise
        subprocess.Popen(["notepad.exe", os.fspath(path)])


def label_fg(level: str) -> str:
    return {"error": ERROR_FG, "warning": WARN_FG, "ok": OK_FG, "muted": MUTED_FG}.get(level, "")
