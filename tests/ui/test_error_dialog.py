"""Tests for aTrain/components/dialogs/error.py.

A long traceback used to grow the dialog past the window, which pushed the Exit
and Copy Error buttons out of reach. The `user` fixture has no layout engine, so
these tests check the Tailwind classes that bound the height instead of pixels.
"""

from aTrain.components.dialogs.error import dialog_error
from nicegui import ui
from nicegui.testing import User

LONG_TRACEBACK = "x\n" * 500


async def _open_error_dialog(user: User):
    @ui.page("/boom")
    def boom():
        dialog_error("boom", LONG_TRACEBACK)

    await user.open("/boom")
    await user.should_see("We encountered an error!")


def _classes(element) -> set[str]:
    return set(element.classes)


async def test_error_dialog_card_is_limited_to_the_viewport(user: User):
    await _open_error_dialog(user)
    card = user.find(kind=ui.card).elements.pop()
    assert "max-h-[90vh]" in _classes(card)


async def test_error_dialog_traceback_box_is_height_limited_and_scrolls(user: User):
    await _open_error_dialog(user)
    traceback_label = user.find(kind=ui.label, content="x").elements.pop()
    classes = _classes(traceback_label)
    assert any(name.startswith("max-h-") for name in classes)
    assert classes & {"overflow-auto", "overflow-y-auto"}


async def test_error_dialog_keeps_exit_and_copy_buttons(user: User):
    await _open_error_dialog(user)
    await user.should_see("Exit")
    await user.should_see("Copy Error")


async def test_error_dialog_button_row_stays_visible_when_the_card_scrolls(user: User):
    await _open_error_dialog(user)
    exit_button = user.find(kind=ui.button, content="Exit").elements.pop()
    button_row = exit_button.parent_slot.parent
    assert {"sticky", "-bottom-8"} <= _classes(button_row)
