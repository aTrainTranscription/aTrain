"""The start page warns once per start while OneDrive syncs aTrain's folder (#392)."""

import aTrain_core.transcribe  # noqa: F401  pre-import so the splash import is instant
from aTrain.components.dialogs import synced_folder as dialog
from aTrain.utils import synced_folder
from nicegui.testing import User

WARNING = "synced to OneDrive"


async def open_start_page(user: User, new_start=True):
    if new_start:
        dialog._warned = False
    await user.open("/")
    await user.should_see("Start", retries=100)


async def test_warns_once_per_start(monkeypatch, user: User):
    monkeypatch.setattr(synced_folder, "in_onedrive", lambda path: True)
    await open_start_page(user)
    await user.should_see(WARNING)
    user.find("OK").click()
    await open_start_page(user, new_start=False)
    await user.should_not_see(WARNING)
    await open_start_page(user)
    await user.should_see(WARNING)
    user.find("Do not warn again").click()
    user.find("OK").click()
    await open_start_page(user)
    await user.should_not_see(WARNING)


async def test_no_warning_without_onedrive(monkeypatch, user: User):
    monkeypatch.setattr(synced_folder, "in_onedrive", lambda path: False)
    await open_start_page(user)
    await user.should_not_see(WARNING)
