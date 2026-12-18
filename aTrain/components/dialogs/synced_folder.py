from aTrain.utils import synced_folder
from aTrain_core.globals import ATRAIN_DIR
from nicegui import app, ui

_warned = False  # once per start, until "Do not warn again"


def warn_if_synced() -> None:
    global _warned
    if _warned or app.storage.general.get("synced_folder_warning_off"):
        return
    if not synced_folder.in_onedrive(ATRAIN_DIR):
        return
    _warned = True
    with ui.dialog(value=True).props("persistent") as dialog, ui.card().classes("w-[500px] p-8"):
        ui.label("Your aTrain folder is synced to OneDrive").classes("font-bold text-lg")
        ui.label(
            f"OneDrive uploads {ATRAIN_DIR}, transcripts included. To keep them on this "
            "device, turn off OneDrive's backup of Documents or set ATRAIN_USER_DIR to a "
            "folder that is not synced."
        )
        ui.checkbox("Do not warn again").bind_value_to(
            app.storage.general, "synced_folder_warning_off"
        )
        ui.button("OK", color="dark", on_click=dialog.close).props("unelevated no-caps")
