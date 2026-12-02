"""The macOS native window picks the file with pywebview's own file dialog.

The web page's file dialog (`<input type="file">` behind "Select File") does
not open in pywebview's macOS window (#307), the same reason Linux and Flatpak
use a native picker. The test pretends to be macOS on any CI platform.
"""

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import aTrain_core.globals
import aTrain_core.transcribe  # pre-import so the splash import is instant
import pytest
from aTrain.components.settings import file as file_component
from nicegui import app, ui
from nicegui.testing import User

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sample_short.mp3"


@pytest.fixture
def macos_window(monkeypatch) -> Mock:
    """A native window on macOS whose file dialog returns the fixture."""
    window = Mock()  # stands in for NiceGUI's proxy of the native window
    window.create_file_dialog = AsyncMock(return_value=(str(FIXTURE),))
    # The page module is imported fresh per test and reads the globals then;
    # the component module persists, so patch its copies too.
    for module in (aTrain_core.globals, file_component):
        monkeypatch.setattr(module, "FLATPAK", False)
        monkeypatch.setattr(module, "LINUX", False)
        monkeypatch.setattr(module, "MACOS", True, raising=False)
    monkeypatch.setattr(app.native, "main_window", window)
    return window


async def test_select_file_opens_the_native_dialog_on_macos(macos_window, user: User):
    await user.open("/")
    await user.should_see(marker="add_to_queue", retries=100)

    user.find(kind=ui.button, content="Select File").click()

    await user.should_see(FIXTURE.name)
    macos_window.create_file_dialog.assert_awaited_once()


@pytest.fixture
def portal_dialog(monkeypatch):
    """A Linux window whose portal dialog stays open until `close` is set."""
    dialog = SimpleNamespace(
        opened=threading.Event(), close=threading.Event(), done=threading.Event()
    )
    gio, glib, proxy = MagicMock(), MagicMock(), MagicMock()
    gio.DBusProxy.new_sync.return_value = proxy
    gio.File.new_for_uri.return_value.get_path.return_value = str(FIXTURE)
    proxy.call_sync.return_value.unpack.return_value = ("/request",)

    def run_loop():
        dialog.opened.set()
        dialog.close.wait(timeout=3)  # the timeout ends the test if this blocks the UI
        response = Mock()
        response.unpack.return_value = (0, {"uris": [FIXTURE.as_uri()]})
        on_response = proxy.connect.call_args.args[1]
        on_response(proxy, None, "Response", response)
        dialog.done.set()

    glib.MainLoop.return_value.run.side_effect = run_loop
    dialog.run = glib.MainLoop.return_value.run
    repository = SimpleNamespace(Gio=gio, GLib=glib)
    monkeypatch.setitem(sys.modules, "gi", MagicMock(repository=repository))
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    for module in (aTrain_core.globals, file_component):
        monkeypatch.setattr(module, "FLATPAK", False)
        monkeypatch.setattr(module, "LINUX", True)
        monkeypatch.setattr(module, "MACOS", False)
    monkeypatch.setattr(app.native, "main_window", Mock())
    yield dialog
    dialog.close.set()


async def test_the_open_portal_dialog_does_not_block_the_ui(portal_dialog, user: User):
    """The portal call ran on the event loop, so the server stopped answering while
    the dialog was open and the window showed "Connection lost"."""
    await user.open("/")
    await user.should_see("Select File", retries=100)
    select_file = user.find(kind=ui.button, content="Select File")
    (button,) = select_file.elements

    select_file.click()
    for _ in range(100):
        if portal_dialog.opened.is_set():
            break
        await asyncio.sleep(0.01)

    assert portal_dialog.opened.is_set()
    assert not portal_dialog.done.is_set()  # this test runs on the event loop too
    assert not button.enabled  # no second dialog while one is open

    portal_dialog.close.set()
    await user.should_see(FIXTURE.name)
    assert button.enabled
    portal_dialog.run.assert_called_once()
