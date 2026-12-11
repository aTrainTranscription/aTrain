"""Unit tests for aTrain_core/load_resources.py.

`download_model` patches huggingface_hub's `http_get` so the byte progress of a
download lands in the caller's progress dict. The patch used to stay in place
for the life of the worker process; the next download in that worker, without
a progress dict, then wrote to a proxy that was already gone. These tests pin
the module attribute being restored, with `snapshot_download` stubbed out.

The last tests cover `model_is_complete` and `model_url`.
"""

import inspect
from pathlib import Path
from unittest.mock import create_autospec

import httpx
import pytest
from aTrain_core import load_resources
from huggingface_hub import file_download
from huggingface_hub.errors import LocalEntryNotFoundError

MODEL_INFO = {"repo_id": "aTrain-core/test", "revision": "abc", "repo_size": 10}


@pytest.fixture
def stub_download(monkeypatch):
    calls = []
    # Keep the installed Hub's signature: a **kwargs-only stub hides removed
    # arguments such as local_dir_use_symlinks when upgrading the dependency.
    download = create_autospec(
        load_resources.snapshot_download, side_effect=lambda **kw: calls.append(kw)
    )
    monkeypatch.setattr(load_resources, "snapshot_download", download)
    return calls


def test_http_get_is_restored_after_a_download_with_progress(tmp_path, stub_download):
    original = file_download.http_get
    original_xet = file_download.xet_get
    progress = {"current": 0, "total": 999999}

    load_resources.download_model(tmp_path, MODEL_INFO, progress=progress)

    assert file_download.http_get is original
    assert file_download.xet_get is original_xet
    assert progress["total"] == 10
    assert stub_download[0]["local_dir"] == tmp_path


def test_http_get_is_restored_when_the_download_fails(tmp_path, monkeypatch):
    original = file_download.http_get
    original_xet = file_download.xet_get

    def boom(**kw):
        raise OSError("connection lost")

    monkeypatch.setattr(load_resources, "snapshot_download", boom)

    with pytest.raises(OSError):
        load_resources.download_model(
            tmp_path, MODEL_INFO, progress={"current": 0, "total": 999999}
        )

    assert file_download.http_get is original
    assert file_download.xet_get is original_xet


def test_http_get_is_untouched_without_progress(tmp_path, stub_download):
    original = file_download.http_get
    original_xet = file_download.xet_get

    load_resources.download_model(tmp_path, MODEL_INFO)

    assert file_download.http_get is original
    assert file_download.xet_get is original_xet


@pytest.mark.parametrize("name", ["http_get", "xet_get"])
def test_hub_download_functions_accept_the_progress_bar(name):
    # download_model passes `_tqdm_bar` to both; a Hub upgrade that drops it
    # would only fail at download time.
    assert "_tqdm_bar" in inspect.signature(getattr(file_download, name)).parameters


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(httpx.ConnectError("[Errno 51] Network is unreachable"), id="httpx"),
        pytest.param(LocalEntryNotFoundError("cannot find the files"), id="hub-offline"),
    ],
)
def test_download_model_reports_a_network_failure_as_no_connection(tmp_path, monkeypatch, failure):
    def offline(**kw):
        raise failure

    monkeypatch.setattr(load_resources, "snapshot_download", offline)

    with pytest.raises(ConnectionError, match=r"^No connection to Hugging Face") as error:
        load_resources.download_model(tmp_path, MODEL_INFO)

    assert str(failure) in str(error.value)
    assert error.value.__cause__ is failure


def test_download_model_passes_other_errors_through(tmp_path, monkeypatch):
    def broken(**kw):
        raise ValueError("bad revision")

    monkeypatch.setattr(load_resources, "snapshot_download", broken)

    with pytest.raises(ValueError, match="bad revision"):
        load_resources.download_model(tmp_path, MODEL_INFO)


# --- get_model: leftovers of the Hub's local_dir bookkeeping ----------------

DOWNLOAD_CACHE = ".cache/huggingface/download"


@pytest.fixture
def fake_hub(tmp_path, monkeypatch):
    """One model whose fake download leaves the files plus the Hub's bookkeeping."""
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    monkeypatch.setattr(load_resources, "MODELS_DIR", models_dir)
    monkeypatch.setattr(load_resources, "REQUIRED_MODELS_DIR", models_dir)
    manifest = {"config.json": "sha256:0", "weights.bin": "sha256:0"}
    monkeypatch.setattr(
        load_resources, "load_model_config_file", lambda: {"fake": {"files": manifest}}
    )
    monkeypatch.setattr(load_resources, "verify_model", lambda path, manifest: [])

    def download(model_path, model_info, progress=None):
        model_path.mkdir(parents=True, exist_ok=True)
        (model_path / "config.json").touch()
        (model_path / "weights.bin").touch()
        cache = model_path / DOWNLOAD_CACHE
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "weights.bin.incomplete").touch()
        (cache / "weights.bin.metadata").touch()

    monkeypatch.setattr(load_resources, "download_model", download)
    return models_dir / "fake"


def test_get_model_removes_incomplete_files_after_a_download(fake_hub):
    load_resources.get_model("fake")

    assert list((fake_hub / ".cache").rglob("*.incomplete")) == []
    assert (fake_hub / "weights.bin").is_file()
    assert (fake_hub / DOWNLOAD_CACHE / "weights.bin.metadata").is_file()


def test_get_model_removes_an_incomplete_file_of_an_earlier_interrupted_download(fake_hub):
    stale = fake_hub / DOWNLOAD_CACHE / "old.bin.incomplete"
    stale.parent.mkdir(parents=True)
    stale.touch()
    (fake_hub / "config.json").touch()  # weights.bin is missing, so it downloads again

    load_resources.get_model("fake")

    assert not stale.exists()


def test_get_model_succeeds_when_a_partial_file_cannot_be_deleted(fake_hub, monkeypatch):
    """A partial file held open (Windows) or removed by a parallel download must not fail it."""
    unlink = Path.unlink

    def locked(path, *args, **kwargs):
        if path.suffix == ".incomplete":
            raise PermissionError(f"file is in use: {path}")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked)

    assert load_resources.get_model("fake") == fake_hub


@pytest.fixture
def one_model(tmp_path, monkeypatch):
    """A models folder and a config with one model of two files."""
    config = {"m": {"repo_id": "org/m", "revision": "abc", "files": {"a": "x", "sub/b": "y"}}}
    monkeypatch.setattr(load_resources, "load_model_config_file", lambda: config)
    monkeypatch.setattr(load_resources, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(load_resources, "REQUIRED_MODELS", [])
    return tmp_path / "m"


def test_model_is_complete_needs_every_file_of_the_manifest(one_model):
    assert not load_resources.model_is_complete("m"), "no folder yet"

    one_model.mkdir()
    (one_model / "a").write_text("")
    assert not load_resources.model_is_complete("m"), "sub/b is missing"

    (one_model / "sub").mkdir()
    (one_model / "sub" / "b").write_text("")
    assert load_resources.model_is_complete("m")


def test_model_url_names_repo_and_revision(one_model):
    assert load_resources.model_url("m") == "https://huggingface.co/org/m/tree/abc"
