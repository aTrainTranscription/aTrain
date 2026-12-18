"""Unit tests for aTrain_core/load_resources.py.

`download_model` patches huggingface_hub's `http_get` so the byte progress of a
download lands in the caller's progress dict. The patch used to stay in place
for the life of the worker process; the next download in that worker, without
a progress dict, then wrote to a proxy that was already gone. These tests pin
the module attribute being restored, with `snapshot_download` stubbed out.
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
SIGNED_URL = "https://cdn.example/xorbs/abc?Policy=p&Signature=s"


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


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(ValueError("bad revision"), id="value-error"),
        pytest.param(RuntimeError("Data processing error"), id="other-runtime-error"),
    ],
)
def test_download_model_passes_other_errors_through(tmp_path, monkeypatch, failure):
    def broken(**kw):
        raise failure

    monkeypatch.setattr(load_resources, "snapshot_download", broken)

    with pytest.raises(type(failure), match=str(failure)):
        load_resources.download_model(tmp_path, MODEL_INFO)


def test_download_model_reports_a_lost_xet_connection_without_the_signed_url(tmp_path, monkeypatch):
    """hf_xet has no error class for a lost connection. Its RuntimeError names the signed URL."""
    failure = RuntimeError(f"Task error: error sending request for url ({SIGNED_URL})")

    def offline(**kw):
        raise failure

    monkeypatch.setattr(load_resources, "snapshot_download", offline)

    with pytest.raises(ConnectionError, match=r"^No connection to Hugging Face") as error:
        load_resources.download_model(tmp_path, MODEL_INFO)

    assert "url (https://cdn.example/xorbs/abc)" in str(error.value)
    assert error.value.__cause__ is failure


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            f"error sending request for url ({SIGNED_URL})",
            "error sending request for url (https://cdn.example/xorbs/abc)",
            id="in-parentheses",
        ),
        pytest.param(
            "first 'https://a.example/x?S=1' then https://b.example/y?T=2",
            "first 'https://a.example/x' then https://b.example/y",
            id="two-urls",
        ),
        pytest.param("HTTPS://cdn.example/x?Signature=s", "HTTPS://cdn.example/x", id="capitals"),
    ],
)
def test_without_url_queries_cuts_the_query(text, expected):
    assert load_resources.without_url_queries(text) == expected


def test_without_url_queries_keeps_other_text():
    text = "Is it complete? See https://huggingface.co/org/m/tree/abc, then 'retry'."

    assert load_resources.without_url_queries(text) == text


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
