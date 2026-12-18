from collections.abc import Callable

from nicegui import ui


def dialog_delete(question: str, on_confirm: Callable[[], object]):
    with ui.dialog(value=True) as dialog, ui.card().classes("p-8"):
        dialog.props("persistent")
        # wrap-anywhere: a long file name in the question must wrap.
        ui.label(question).classes("wrap-anywhere")
        ui.separator()
        with ui.row().classes("w-full justify-end"):
            btn_cancel = ui.button("Cancel", color="gray-100").on_click(dialog.close)
            btn_cancel.props("unelevated no-caps text-color=dark")
            btn_confirm = ui.button("Confirm", color="dark")
            btn_confirm.props("unelevated no-caps")
            btn_confirm.on_click(lambda: (on_confirm(), ui.navigate.reload()))
