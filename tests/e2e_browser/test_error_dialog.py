"""The error dialog keeps Exit and Copy Error in the window (#394 item 4).

tests/ui/test_error_dialog.py checks the classes; only a browser shows where
the buttons end up. A window of 500 px is too short for the whole dialog, so
without the fix the buttons sit below its edge.
"""

from pathlib import Path

from playwright.sync_api import Page, expect


def test_error_dialog_buttons_stay_in_the_window(
    atrain_server: str, page: Page, tmp_path: Path
) -> None:
    empty = tmp_path / "empty.mp3"
    empty.touch()
    page.set_viewport_size({"width": 1280, "height": 500})
    page.goto(atrain_server)
    page.locator("input[type=file]").set_input_files(empty)
    page.get_by_role("button", name="Start").click()
    expect(page.get_by_text("We encountered an error!")).to_be_visible(timeout=120_000)

    page.get_by_text("Show Traceback").click()
    # Quasar animates the opening with an inline height; it is cleared once open.
    # Checked any earlier, the buttons are still where the closed dialog had them.
    expect(page.locator(".q-dialog .q-expansion-item__content")).to_have_attribute("style", "")
    for name in ("Exit", "Copy Error"):
        expect(page.get_by_role("button", name=name)).to_be_in_viewport()
