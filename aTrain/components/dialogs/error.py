from importlib.resources import files
from pathlib import Path
from typing import cast

from aTrain_core.load_resources import without_url_queries
from nicegui import ui

GIF_ERROR = cast(Path, files("aTrain") / "static" / "images" / "warning.gif")


def dialog_error(error: str, traceback: str):
    # The error text of a failed download can contain a signed URL. Cut the part after "?"
    # from the message and the traceback, so the dialog and "Copy Error" do not show the
    # signature.
    error, traceback = without_url_queries(error), without_url_queries(traceback)
    with ui.dialog(value=True).props("persistent"), ui.card() as card:
        card.classes("w-[500px] max-h-[90vh] p-8 gap-3")
        ui.label("We encountered an error!").classes("font-bold text-dark text-lg")
        ui.separator()
        ui.image(GIF_ERROR).classes("w-1/2 h-1/2 mx-auto")
        with ui.column().classes("gap-1"):
            ui.label("The following error occured:").classes("font-bold text-dark")
            # A URL has no spaces, so the browser cannot wrap it. wrap-anywhere lets the line
            # break inside the URL.
            ui.label(error).classes("wrap-anywhere")
        ui.separator()
        with ui.expansion("Show Traceback").classes("bg-gray-200 w-full"):
            lbl_traceback = ui.label(traceback)
            lbl_traceback.classes("max-h-[30vh] overflow-auto w-full font-light text-xs p-2")
        ui.separator()
        with ui.row().classes(
            "justify-between w-full items-center sticky -bottom-8 -mb-8 pb-8 bg-white"
        ):
            btn_copy = ui.button("Copy Error", color="gray-200", icon="content_copy")
            btn_copy.props("unelevated no-caps text-color=dark size=0.8rem")
            btn_exit = ui.button("Exit", color="dark")
            btn_exit.props("unelevated no-caps")
        btn_copy.on_click(lambda: copy_error(error, traceback))
        btn_exit.on_click(ui.navigate.reload)


def copy_error(error: str, traceback: str):
    text = f"Error: {error}\n\n{traceback}"
    ui.clipboard.write(text)
    ui.notify("Error copied")
