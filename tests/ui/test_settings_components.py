"""Interaction tests for the always-visible transcribe-page settings.

Covers the four settings always visible on `/`: speaker-detection,
speaker-count, language, model. Mounts the real transcribe page and
drives each through the NiceGUI in-process `user` fixture, asserting
their user-visible state transitions (storage binding, default-value
selection, select-option changes, visibility binding).

Out of scope here — `advanced_settings` (GPU, compute-type, cpu-threads,
temperature, initial-prompt) sits behind a dialog and lazy-imports
`torch.cuda`; it is a separate follow-up.

The transcribe page is the natural place to exercise these components —
each one is mounted there exactly as a user sees it (rather than in a
synthetic test page), which keeps the test environment honest.
"""

import asyncio
from pathlib import Path

import aTrain_core.transcribe  # pre-import so the splash import is instant
import pytest
from aTrain.components.settings import model as model_component
from aTrain.utils import transcription
from nicegui import app, core, run, ui
from nicegui.testing import User

# app.storage.general is cleared between tests by NiceGUI's own
# `nicegui_reset_globals` fixture (autouse via the `user` fixture chain),
# which calls app.reset() → self.storage.clear() and binding.reset().
# No explicit per-test storage cleanup needed.


@pytest.fixture
def known_models(monkeypatch):
    """Make input_model see a predictable set of models (`tiny`, `base`)
    regardless of what's downloaded on the host."""
    monkeypatch.setattr(model_component, "read_transcription_models", lambda: ["tiny", "base"])


def _find_ancestor_column(user: User, label_text: str) -> ui.column:
    """Locate the `ui.column` whose subtree contains a label with the given text.

    Walks the client's full element registry — `user.find(ui.column)` skips
    elements with `visible=False`, which is exactly the case we need to assert
    for the speaker-count visibility binding.
    """
    for element in user.client.elements.values():
        if getattr(element, "text", None) == label_text and element.parent_slot:
            parent = element.parent_slot.parent
            while parent is not None:
                if isinstance(parent, ui.column):
                    return parent
                parent = parent.parent_slot.parent if parent.parent_slot else None
    raise AssertionError(f"no ui.column ancestor found for label {label_text!r}")


# --- speaker_detection: switch toggles, value writes into storage ----------


async def test_speaker_detection_toggle_writes_storage(user: User):
    await user.open("/")
    await user.should_see("Speaker Detection", retries=100)
    # Select the speaker-detection switch by its mark — `find(ui.switch)`
    # alone would also match the GPU switch inside advanced_settings if
    # that dialog ever defaults open.
    user.find(marker="switch_speaker_detection").click()
    assert app.storage.general["speaker_detection"] is True
    user.find(marker="switch_speaker_detection").click()
    assert app.storage.general["speaker_detection"] is False


# --- speaker_count: column visibility binds to speaker_detection -----------


async def test_speaker_count_column_visibility_follows_detection(user: User):
    # The column wrapping "Number of Speakers" binds its `.visible` attribute
    # to app.storage.general["speaker_detection"]. should_see / should_not_see
    # only check element existence (the DOM keeps hidden elements), so we
    # assert the `.visible` attribute on the column directly.
    await user.open("/")
    await user.should_see("Speaker Detection", retries=100)
    column = _find_ancestor_column(user, "Number of Speakers")
    assert column.visible is False  # detection off / missing → hidden
    user.find(marker="switch_speaker_detection").click()  # enable detection
    assert column.visible is True
    user.find(marker="switch_speaker_detection").click()  # disable again
    assert column.visible is False


# --- language: select falls back to first available language for a model ---


async def test_language_select_picks_default_for_known_model(user: User, known_models):
    # With `tiny` as the first available model, input_model writes
    # model="tiny" into storage; input_language then seeds language to the
    # first key in languages.json for that model, which is "auto-detect"
    # for the multilingual tiny model.
    await user.open("/")
    await user.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "tiny"
    assert app.storage.general["language"] == "auto-detect"


# --- language: opening the select and picking a different option ----------


async def test_language_select_change_writes_storage(user: User, known_models):
    await user.open("/")
    await user.should_see("Select Language", retries=100)
    # input_language tags its select with `.mark("select_language")`, which
    # lets us drive it directly: first click opens the popup, second click
    # on the option label picks it.
    user.find(marker="select_language").click()
    user.find("english").click()
    assert app.storage.general["language"] == "en"


# --- model: default seeded on first render --------------------------------


async def test_model_default_seeded_on_first_render(user: User, known_models):
    await user.open("/")
    await user.should_see("Select Model", retries=100)
    # `tiny` is the first entry → input_model picks it as the default.
    assert app.storage.general["model"] == "tiny"


# --- model: changing the model select also refreshes the language list ----


async def test_model_select_change_writes_storage_and_refreshes_language(user: User, known_models):
    await user.open("/")
    await user.should_see("Select Model", retries=100)
    assert app.storage.general["model"] == "tiny"
    # Pick the model select by its mark and drive its value. `set_value`
    # triggers the on_value_change handler which then calls
    # update_language_options.
    model_select = next(iter(user.find(marker="select_model").elements))
    model_select.set_value("base")
    assert app.storage.general["model"] == "base"
    # `base` is also multilingual → update_language_options seeds the first
    # key for the new model, which is "auto-detect".
    assert app.storage.general["language"] == "auto-detect"


# --- multi-client / reload stability when models appear or disappear (#410) -


@pytest.fixture
def dynamic_models(monkeypatch):
    """Mutable model list so a test can add or remove models between page loads."""
    available: list[str] = []
    monkeypatch.setattr(model_component, "read_transcription_models", lambda: list(available))
    monkeypatch.setattr(transcription, "read_transcription_models", lambda: list(available))
    return available


async def test_first_transcription_uses_default_only_while_no_models_are_installed(
    dynamic_models, user, monkeypatch
):
    await user.open("/")
    await user.should_see("Select Model", retries=100)
    selector = next(iter(user.find(marker="select_model").elements))
    assert "large-v3-turbo" in selector.props["hint"]
    settings_seen = []
    errors = []

    async def capture(func, *, settings):
        settings_seen.append((settings.model, settings.language))
        return settings.file_id

    monkeypatch.setattr(run, "cpu_bound", capture)
    monkeypatch.setattr(
        aTrain_core.transcribe, "prepare_transcription", lambda path: (path, "file-id", "ts")
    )
    monkeypatch.setattr(transcription, "dialog_process", lambda progress: None)
    monkeypatch.setattr(transcription, "close_dialog_process", lambda: None)
    monkeypatch.setattr(transcription, "dialog_finished", lambda file_id: None)
    monkeypatch.setattr(transcription, "dialog_error", lambda error, **kwargs: errors.append(error))
    app.storage.general.update({"GPU": False, "compute_type": "int8"})
    sample = Path(__file__).parents[1] / "fixtures" / "sample_short.mp3"
    with user:
        await transcription.start_transcription_from_path(sample, sample.name)

    assert errors == []
    assert settings_seen == [("large-v3-turbo", "auto-detect")]
    assert app.storage.general["model"] is None
    assert app.storage.general["language"] is None

    # The empty selector belongs to a stale tab if another tab installed a model.
    dynamic_models.append("tiny")
    with user:
        await transcription.start_transcription_from_path(sample, sample.name)
    assert len(errors) == 1 and "reload" in errors[0]
    assert len(settings_seen) == 1


async def test_model_added_while_running_survives_reloads(dynamic_models, create_user):
    first = create_user()
    await first.open("/")
    await first.should_see("Select Model", retries=100)
    assert app.storage.general["model"] is None
    assert app.storage.general["language"] is None

    # Simulate an external `aTrain_core load tiny` while the first client is still alive.
    dynamic_models.append("tiny")

    second = create_user()
    await second.open("/")
    await second.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "tiny"
    assert app.storage.general["language"] == "auto-detect"
    assert next(iter(second.find(marker="select_model").elements)).value == "tiny"
    assert next(iter(second.find(marker="select_language").elements)).value == "auto-detect"

    # A second reload while the stale client is still alive used to trigger RecursionError.
    third = create_user()
    await third.open("/")
    await third.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "tiny"
    assert app.storage.general["language"] == "auto-detect"


async def test_language_selection_does_not_loop_across_clients_with_different_models(
    dynamic_models, create_user
):
    dynamic_models.append("faster-distil-english")
    first = create_user()
    await first.open("/")
    await first.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "faster-distil-english"
    assert app.storage.general["language"] == "en"

    dynamic_models.append("large-swedish")
    second = create_user()
    await second.open("/")
    await second.should_see("Select Language", retries=100)
    model_select = next(iter(second.find(marker="select_model").elements))
    model_select.set_value("large-swedish")
    assert app.storage.general["model"] == "large-swedish"
    assert app.storage.general["language"] == "sv"

    third = create_user()
    await third.open("/")
    await third.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "large-swedish"
    assert app.storage.general["language"] == "sv"


async def test_model_removed_and_replaced_across_reloads(dynamic_models, create_user):
    dynamic_models.append("tiny")
    first = create_user()
    await first.open("/")
    await first.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "tiny"

    dynamic_models.clear()
    second = create_user()
    await second.open("/")
    await second.should_see("Select Model", retries=100)
    assert app.storage.general["model"] is None
    assert app.storage.general["language"] is None

    dynamic_models.append("base")
    third = create_user()
    await third.open("/")
    await third.should_see("Select Language", retries=100)
    assert app.storage.general["model"] == "base"
    assert app.storage.general["language"] == "auto-detect"


async def test_run_pipeline_uses_initiating_tab_selections_across_tabs(
    monkeypatch, dynamic_models, create_user
):
    dynamic_models.extend(["tiny", "base"])

    tab_a = create_user()
    await tab_a.open("/")
    await tab_a.should_see("Select Language", retries=100)

    tab_b = create_user()
    await tab_b.open("/")
    await tab_b.should_see("Select Language", retries=100)

    # Change model and language in Tab B; Tab A still shows tiny + auto-detect.
    next(iter(tab_b.find(marker="select_model").elements)).set_value("base")
    next(iter(tab_b.find(marker="select_language").elements)).set_value("en")
    assert app.storage.general["model"] == "base"
    assert app.storage.general["language"] == "en"
    assert next(iter(tab_a.find(marker="select_model").elements)).value == "tiny"
    assert next(iter(tab_a.find(marker="select_language").elements)).value == "auto-detect"

    validated: list[tuple[str | None, str | None]] = []
    settings_seen: list[tuple[str | None, str | None]] = []
    errors: list[str] = []
    done = asyncio.Event()

    async def fake_materialise(self, directory, filename):
        return directory / filename

    async def fake_cpu_bound(func, *args, **kwargs):
        return "file-id"

    def fake_check(filename, model, language, device):
        validated.append((model, language))

    def fake_settings(**kwargs):
        settings_seen.append((kwargs["model"], kwargs["language"]))
        return kwargs

    def fake_finished(file_id):
        done.set()

    def fake_error(error, *args, **kwargs):
        errors.append(error)
        done.set()

    for name, value in (
        ("dialog_process", lambda progress: None),
        ("close_dialog_process", lambda: None),
        ("dialog_error", fake_error),
        ("dialog_finished", fake_finished),
        ("check_inputs_transcribe", fake_check),
        ("Settings", fake_settings),
    ):
        monkeypatch.setattr(transcription, name, value)
    monkeypatch.setattr(transcription.UploadPayload, "materialise", fake_materialise)
    monkeypatch.setattr(
        aTrain_core.transcribe, "prepare_transcription", lambda path: (path, "file-id", "ts")
    )
    monkeypatch.setattr(run, "cpu_bound", fake_cpu_bound)

    # Start via Tab A's upload widget (real handle_event / slot dispatch path).
    tab_a_upload = next(e for e in tab_a.client.elements.values() if isinstance(e, ui.upload))
    await tab_a_upload.handle_uploads(
        [ui.upload.SmallFileUpload(name="sample.mp3", content_type="audio/mpeg", _data=b"")]
    )
    await asyncio.wait_for(done.wait(), timeout=5)

    # Also verify the native-picker entry point invoked in Tab A's context.
    with tab_a:
        await transcription.start_transcription_from_path(Path("sample.mp3"), "sample.mp3")

    # Verify Tab B uses its own displayed selections.
    done.clear()
    tab_b_upload = next(e for e in tab_b.client.elements.values() if isinstance(e, ui.upload))
    await tab_b_upload.handle_uploads(
        [ui.upload.SmallFileUpload(name="sample.mp3", content_type="audio/mpeg", _data=b"")]
    )
    await asyncio.wait_for(done.wait(), timeout=5)

    # Without an active page slot, run_pipeline falls back to app.storage.general cleanly.
    await transcription.run_pipeline(
        transcription.UploadPayload(name="sample.mp3", path=Path("sample.mp3"))
    )

    assert core.script_mode is False
    assert validated == [
        ("tiny", "auto-detect"),
        ("tiny", "auto-detect"),
        ("base", "en"),
        ("base", "en"),
    ]
    assert settings_seen == [
        ("tiny", "auto-detect"),
        ("tiny", "auto-detect"),
        ("base", "en"),
        ("base", "en"),
    ]
    assert errors == []

    # A model removed after Tab A loaded must not be downloaded again from Tab A.
    dynamic_models.remove("tiny")
    done.clear()
    await tab_a_upload.handle_uploads(
        [ui.upload.SmallFileUpload(name="sample.mp3", content_type="audio/mpeg", _data=b"")]
    )
    await asyncio.wait_for(done.wait(), timeout=5)
    assert len(errors) == 1 and "no longer installed" in errors[0]
    assert len(settings_seen) == 4

    # A language picked in Tab A is stored with Tab A's model, not Tab B's.
    tab_a_model = next(iter(tab_a.find(marker="select_model").elements))
    tab_a_language = next(iter(tab_a.find(marker="select_language").elements))
    tab_a_language.set_value("fr")
    assert (app.storage.general["model"], app.storage.general["language"]) == ("tiny", "fr")

    # Switching Tab A's model keeps Tab A's language, even after Tab B saved another one.
    next(iter(tab_b.find(marker="select_language").elements)).set_value("en")
    tab_a_model.set_value("base")
    assert tab_a_language.value == "fr"
    assert (app.storage.general["model"], app.storage.general["language"]) == ("base", "fr")
