"""Interaction tests for the /archive page.

Drives the buttons on the archive page through the NiceGUI in-process
`user` fixture and asserts the resulting filesystem state. Directory-open and
browser-download actions are monkeypatched to recorders so the tests do not
start a file manager or download a file.
"""

from unittest.mock import Mock

import aTrain_core.globals as core_globals
import pytest
from aTrain.utils import archive as archive_utils
from nicegui import app, ui
from nicegui.testing import User


@pytest.fixture
def archive_root(tmp_path, monkeypatch):
    """Redirect TRANSCRIPT_DIR to a tmp dir on every module that rebound it,
    so the page reads/writes inside the test sandbox."""
    root = tmp_path / "transcriptions"
    root.mkdir()
    for module in (core_globals, archive_utils):
        monkeypatch.setattr(module, "TRANSCRIPT_DIR", root)
    return root


def _seed(root, *names):
    """Create transcription subdirectories under root. No metadata file →
    read_metadata_from_dir_name fallback path."""
    for name in names:
        (root / name).mkdir()


LONG_NAME = "A_very_long_file_name_without_any_spaces_0123456789_0123456789_0123456789.mp3"


@pytest.fixture
def show_recorder(monkeypatch):
    """Replace open_file_directory with a recorder so the test doesn't
    actually shell out to xdg-open / show-in-file-manager.

    Patched on the persistent utils module (the page module is re-imported
    fresh per test and copies the name at import time), so this fixture must
    be listed before `user` in the test signature."""
    calls = []
    monkeypatch.setattr(archive_utils, "open_file_directory", lambda file_id: calls.append(file_id))
    return calls


@pytest.fixture
def download_recorder(monkeypatch):
    """Replace browser downloads with a recorder.

    Patch the persistent utility module before ``user`` imports the page and
    binds the function alias.
    """
    calls = []
    monkeypatch.setattr(
        archive_utils, "download_file_directory", lambda file_id: calls.append(file_id)
    )
    return calls


@pytest.fixture
def browser_mode(monkeypatch):
    """Render the page as a browser-only app rather than a native window."""
    monkeypatch.setattr(app.native, "main_window", None)


@pytest.fixture
def native_mode(monkeypatch):
    """Render the page as a native-window app."""
    monkeypatch.setattr(app.native, "main_window", Mock())


# --- list rendering --------------------------------------------------------


async def test_archive_empty_renders_headers(user: User, archive_root):
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    await user.should_see("Show All")
    await user.should_see("Delete All")
    # No transcriptions seeded → only the column-headers row is rendered.
    await user.should_not_see("delete")  # per-row delete button absent
    await user.should_not_see("open")
    await user.should_not_see("download")


async def test_archive_lists_seeded_transcriptions(user: User, archive_root):
    # read_metadata_from_dir_name puts directory[20:] into "filename"; the
    # first 20 chars are the timestamp slot. Pick names long enough that the
    # filename portion is recognisable for the assertion.
    _seed(archive_root, "2024-01-01-10-00-00-recordingA", "2024-01-02-10-00-00-recordingB")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    await user.should_see("recordingA")
    await user.should_see("recordingB")


async def test_archive_renders_with_empty_metadata_file(user: User, archive_root):
    _seed(archive_root, "2024-01-01-10-00-00-emptyMeta")
    (archive_root / "2024-01-01-10-00-00-emptyMeta" / archive_utils.METADATA_FILENAME).touch()
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    await user.should_see("emptyMeta")


async def test_archive_file_name_wraps_inside_a_long_word(user: User, archive_root):
    # The `user` fixture does not compute a layout, so this test checks for the class
    # wrap-anywhere and not for pixel positions.
    _seed(archive_root, f"2024-01-01-10-00-00-{LONG_NAME}")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    name_label = user.find(kind=ui.label, content=LONG_NAME).elements.pop()
    assert "wrap-anywhere" in name_label.classes


# --- per-row delete (asks first) -------------------------------------------


async def test_archive_row_delete_button_asks_before_deleting(user: User, archive_root):
    # One seeded row → the page shows exactly one "delete" button, so
    # user.find("delete").click() unambiguously targets that row's handler.
    # The first 20 characters of the directory name are the timestamp slot, the
    # rest is the filename the page shows.
    _seed(archive_root, "2024-01-01-10-00-00-recordingA")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("delete").click()
    await user.should_see("Are you sure you want to delete")
    question = user.find(kind=ui.label, content="Are you sure you want to delete").elements.pop()
    assert "recordingA" in question.text
    assert [p.name for p in archive_root.iterdir()] == ["2024-01-01-10-00-00-recordingA"]


async def test_archive_row_delete_question_wraps_inside_a_long_word(user: User, archive_root):
    # The question of the delete dialog contains the file name. Without wrap-anywhere a long
    # name was wider than the dialog card.
    _seed(archive_root, f"2024-01-01-10-00-00-{LONG_NAME}")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("delete").click()
    await user.should_see("Are you sure you want to delete")
    question = user.find(kind=ui.label, content="Are you sure you want to delete").elements.pop()
    assert "wrap-anywhere" in question.classes


async def test_archive_row_delete_confirm_removes_directory(user: User, archive_root):
    # The handler calls delete_transcription(file_id) + ui.navigate.reload();
    # reload is a no-op in the in-process user fixture, so we assert on the
    # filesystem instead of re-rendering.
    _seed(archive_root, "rec1")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("delete").click()
    await user.should_see("Are you sure you want to delete")
    user.find("Confirm").click()
    assert list(archive_root.iterdir()) == []


async def test_archive_row_delete_cancel_keeps_directory(user: User, archive_root):
    _seed(archive_root, "rec1")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("delete").click()
    await user.should_see("Are you sure you want to delete")
    user.find("Cancel").click()
    assert [p.name for p in archive_root.iterdir()] == ["rec1"]


# --- show buttons (mocked open_file_directory) ----------------------------


async def test_archive_show_all_button_invokes_show_with_all(
    archive_root, show_recorder, user: User
):
    await user.open("/archive")
    await user.should_see("Show All", retries=100)
    user.find("Show All").click()
    assert show_recorder == ["all"]


async def test_archive_row_download_button_invokes_download_with_file_id(
    archive_root, browser_mode, show_recorder, download_recorder, user: User
):
    # Browser mode exposes a download action instead of opening a directory
    # on the host machine.
    _seed(archive_root, "rec1")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("download").click()
    assert download_recorder == ["rec1"]
    assert show_recorder == []


async def test_archive_row_open_button_invokes_show_with_file_id_in_native_mode(
    archive_root, native_mode, show_recorder, download_recorder, user: User
):
    _seed(archive_root, "rec1")
    await user.open("/archive")
    await user.should_see("Archive", retries=100)
    user.find("open").click()
    assert show_recorder == ["rec1"]
    assert download_recorder == []


# --- delete-all dialog ----------------------------------------------------


async def test_archive_delete_all_dialog_confirm_clears_directory(user: User, archive_root):
    _seed(archive_root, "rec1", "rec2", "rec3")
    await user.open("/archive")
    await user.should_see("Delete All", retries=100)
    user.find("Delete All").click()  # opens dialog_delete
    await user.should_see("Are you sure you want to delete all transcriptions?")
    user.find("Confirm").click()
    # delete("all") removed everything and recreated the empty root.
    assert archive_root.exists()
    assert list(archive_root.iterdir()) == []


async def test_archive_delete_all_dialog_cancel_keeps_transcriptions(user: User, archive_root):
    _seed(archive_root, "rec1", "rec2")
    await user.open("/archive")
    await user.should_see("Delete All", retries=100)
    user.find("Delete All").click()
    await user.should_see("Are you sure you want to delete all transcriptions?")
    user.find("Cancel").click()
    # Nothing was deleted.
    assert {p.name for p in archive_root.iterdir()} == {"rec1", "rec2"}
