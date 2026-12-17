from collections.abc import Callable

from nicegui import ui


def dialog_delete(question: str, on_confirm: Callable[[], object]):
    with ui.dialog(value=True) as dialog, ui.card().classes("p-8"):
        dialog.props("persistent")
        ui.label(question)
        ui.separator()
        with ui.row().classes("w-full justify-end"):
            btn_cancel = ui.button("Cancel", color="gray-100").on_click(dialog.close)
            btn_cancel.props("unelevated no-caps text-color=dark")
            btn_confirm = ui.button("Confirm", color="dark")
            btn_confirm.props("unelevated no-caps")
            btn_confirm.on_click(lambda: confirm(dialog, on_confirm))


def confirm(dialog: ui.dialog, on_confirm: Callable[[], object]) -> None:
    # on_confirm returns False to refuse, e.g. while a model downloads; the
    # reload would otherwise orphan that download.
    if on_confirm() is False:
        dialog.close()
        return
    ui.navigate.reload()
