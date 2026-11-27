"""Configure Pad…: the web pad editor, in a native window instead of a browser tab.

The editor itself is unchanged - :mod:`freemicro.webui` serves it on loopback
with a one-time token, exactly as ``freemicro config --web`` does. What this
adds is the frame: an ``NSWindow`` holding a ``WKWebView`` pointed at that URL,
so the editor feels like part of FreeMicro.app rather than a page that might be
lost among forty tabs.

While the window is open the app becomes an ordinary foreground app (Dock icon,
menu bar with an Edit menu) because a ``WKWebView`` only gets Cut/Copy/Paste and
Cmd-W from a main menu, and a menu-bar-only app has none. Closing the window
puts the app back in the corner.

Must be driven from the main thread. All Cocoa calls go through
:mod:`freemicro.menubar.cocoa`.
"""

from __future__ import annotations

import contextlib
import ctypes
import threading
from typing import Any, Callable

from freemicro.menubar import cocoa

HANDLER_CLASS = "FreeMicroConfigWindowHandler"

#: titled | closable | miniaturizable | resizable
_STYLE = 1 | 2 | 4 | 8
_BACKING_BUFFERED = 2
_POLICY_REGULAR = 0

_active: ConfigWindow | None = None


def _dispatch_will_close(this: Any, cmd: Any, notification: Any) -> None:
    if _active is not None:
        _active._on_closed()


class ConfigWindow:
    """One editor window at a time; reopening focuses the existing one."""

    def __init__(
        self,
        app: Any,
        on_open: Callable[[], None] = lambda: None,
        on_close: Callable[[], None] = lambda: None,
    ) -> None:
        self._app = app
        self._on_open = on_open
        self._on_close = on_close
        self._window: Any = None
        self._handler: Any = None
        self._server: Any = None
        self._saved_menu: Any = None

    @property
    def is_open(self) -> bool:
        return self._window is not None

    def show(self) -> None:
        global _active
        if self._window is not None:
            self._front()
            return
        if not cocoa.load_framework("WebKit"):
            raise RuntimeError("WebKit is not available on this Mac")
        self._on_open()
        try:
            self._server = self._start_server()
            _active = self
            with cocoa.Pool():
                self._build(self._server.entry_url)
        except Exception:
            self._stop_server()
            self._window = None
            self._on_close()
            raise

    # -- building ---------------------------------------------------------

    def _start_server(self) -> Any:
        from freemicro.webui.server import create_server

        server = create_server()
        threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="freemicro-config-window",
            daemon=True,
        ).start()
        return server

    def _build(self, url: str) -> None:
        msg, cls = cocoa.msg, cocoa.cls
        rect = cocoa.NSRect(0, 0, 1180, 820)
        window = msg(
            msg(cls("NSWindow"), "alloc"),
            "initWithContentRect:styleMask:backing:defer:",
            rect,
            ctypes.c_ulong(_STYLE),
            ctypes.c_ulong(_BACKING_BUFFERED),
            False,
            argtypes=(cocoa.NSRect, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool),
        )
        msg(window, "setReleasedWhenClosed:", False, argtypes=(ctypes.c_bool,))
        msg(window, "setTitle:", cocoa.nsstring("Configure Pad"), argtypes=(ctypes.c_void_p,))
        msg(
            window, "setFrameAutosaveName:",
            cocoa.nsstring("FreeMicroConfigure"), argtypes=(ctypes.c_void_p,),
        )

        handler_class = cocoa.define_class(
            HANDLER_CLASS, {"windowWillClose:": _dispatch_will_close}
        )
        self._handler = msg(msg(handler_class, "alloc"), "init")
        msg(window, "setDelegate:", self._handler, argtypes=(ctypes.c_void_p,))

        configuration = msg(msg(cls("WKWebViewConfiguration"), "alloc"), "init")
        webview = msg(
            msg(cls("WKWebView"), "alloc"),
            "initWithFrame:configuration:",
            rect,
            configuration,
            argtypes=(cocoa.NSRect, ctypes.c_void_p),
        )
        msg(configuration, "release")
        msg(window, "setContentView:", webview, argtypes=(ctypes.c_void_p,))
        msg(webview, "release")

        nsurl = msg(
            cls("NSURL"), "URLWithString:", cocoa.nsstring(url), argtypes=(ctypes.c_void_p,)
        )
        request = msg(
            cls("NSURLRequest"), "requestWithURL:", nsurl, argtypes=(ctypes.c_void_p,)
        )
        msg(webview, "loadRequest:", request, argtypes=(ctypes.c_void_p,))

        self._window = window
        self._become_regular()
        msg(window, "center")
        self._front()

    def _front(self) -> None:
        cocoa.msg(
            self._app, "activateIgnoringOtherApps:", True, argtypes=(ctypes.c_bool,)
        )
        cocoa.msg(
            self._window, "makeKeyAndOrderFront:", None, argtypes=(ctypes.c_void_p,)
        )

    def _become_regular(self) -> None:
        """Dock icon and a main menu while the window is up - see the module doc."""
        msg = cocoa.msg
        msg(
            self._app, "setActivationPolicy:", _POLICY_REGULAR,
            restype=ctypes.c_bool, argtypes=(ctypes.c_long,),
        )
        self._saved_menu = msg(self._app, "mainMenu")
        msg(self._app, "setMainMenu:", _main_menu(), argtypes=(ctypes.c_void_p,))

    def _become_accessory(self) -> None:
        msg = cocoa.msg
        msg(
            self._app, "setActivationPolicy:", cocoa.ACTIVATION_POLICY_ACCESSORY,
            restype=ctypes.c_bool, argtypes=(ctypes.c_long,),
        )

    # -- closing ----------------------------------------------------------

    def close(self) -> None:
        if self._window is not None:
            cocoa.msg(self._window, "close")

    def _on_closed(self) -> None:
        global _active
        window, self._window = self._window, None
        if window is None:
            return
        _active = None
        self._become_accessory()
        cocoa.msg(window, "setDelegate:", None, argtypes=(ctypes.c_void_p,))
        cocoa.msg(window, "autorelease")
        server = self._server
        self._server = None
        threading.Thread(
            target=_shutdown, args=(server, self._on_close), daemon=True
        ).start()

    def _stop_server(self) -> None:
        server, self._server = self._server, None
        _shutdown(server, lambda: None)


def _shutdown(server: Any, then: Callable[[], None]) -> None:
    """Stop the editor's server and give the pad back, then run ``then``."""
    try:
        # Closing must not raise.
        with contextlib.suppress(Exception):
            if server is not None:
                server.shutdown()
                server.server_close()
                server.api.close()
    finally:
        then()


def _menu_item(title: str, action: str | None, key: str = "") -> Any:
    msg, cls = cocoa.msg, cocoa.cls
    item = msg(
        msg(cls("NSMenuItem"), "alloc"),
        "initWithTitle:action:keyEquivalent:",
        cocoa.nsstring(title),
        cocoa.sel(action) if action else None,
        cocoa.nsstring(key),
        argtypes=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p),
    )
    msg(item, "autorelease")
    return item


def _submenu(title: str, entries: list) -> Any:
    msg, cls = cocoa.msg, cocoa.cls
    holder = _menu_item(title, None)
    menu = msg(
        msg(cls("NSMenu"), "alloc"), "initWithTitle:", cocoa.nsstring(title),
        argtypes=(ctypes.c_void_p,),
    )
    msg(menu, "autorelease")
    for entry in entries:
        native = msg(cls("NSMenuItem"), "separatorItem") if entry is None else _menu_item(*entry)
        msg(menu, "addItem:", native, argtypes=(ctypes.c_void_p,))
    msg(holder, "setSubmenu:", menu, argtypes=(ctypes.c_void_p,))
    return holder


def _main_menu() -> Any:
    """FreeMicro / Edit / Window, with nil-targeted standard actions."""
    msg, cls = cocoa.msg, cocoa.cls
    bar = msg(msg(cls("NSMenu"), "alloc"), "init")
    msg(bar, "autorelease")
    menus = [
        _submenu("FreeMicro", [("Close Window", "performClose:", "w")]),
        _submenu("Edit", [
            ("Undo", "undo:", "z"),
            ("Redo", "redo:", "Z"),
            None,
            ("Cut", "cut:", "x"),
            ("Copy", "copy:", "c"),
            ("Paste", "paste:", "v"),
            ("Select All", "selectAll:", "a"),
        ]),
        _submenu("Window", [
            ("Minimize", "performMiniaturize:", "m"),
            ("Reload", "reload:", "r"),
        ]),
    ]
    for menu in menus:
        msg(bar, "addItem:", menu, argtypes=(ctypes.c_void_p,))
    return bar


__all__ = ["HANDLER_CLASS", "ConfigWindow"]
