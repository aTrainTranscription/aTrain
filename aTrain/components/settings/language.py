from aTrain.utils.models import model_languages
from nicegui import ElementFilter, app, ui


def input_language():
    with ui.column().classes("gap-2"):
        ui.label("Select Language").classes("font-bold text-dark text-md")
        ui.separator()
        options = get_language_options()
        state = app.storage.general
        with ui.select(options=options, value=state.get("language")) as select:
            select.classes("w-full").props("filled bg-color=gray-100 color=dark")
            # One-way binding avoids older clients with different language sets
            # resetting shared storage to None (#410).
            select.mark("select_language").bind_value_to(state, "language")
            select.on_value_change(store_page_model)


def get_language_options() -> dict:
    state = app.storage.general
    model = state.get("model")
    language = state.get("language")
    options = model_languages(model) if model else {}
    if language in options:
        active = language
    elif options:
        active = list(options.keys())[0]
    else:
        active = None
    state["language"] = active
    return options


def update_language_options():
    state = app.storage.general
    for select in ElementFilter(marker="select_language", kind=ui.select):
        # Keep this page's language if the new model supports it, not the one
        # another tab last saved to the shared storage.
        if select.value is not None:
            state["language"] = select.value
        select.set_options(get_language_options(), value=state.get("language"))


def store_page_model():
    # Save the language together with this page's model, so the shared storage
    # never pairs it with a model another tab selected.
    for select in ElementFilter(marker="select_model", kind=ui.select):
        app.storage.general["model"] = select.value
