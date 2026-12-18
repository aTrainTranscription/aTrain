"""Upload requests a browser would not send, against the running app (#363).

The uploader in the page only offers media files and sends file names without a
path. A request sent by a script can carry any file name. Each test opens the
page and lets the browser begin one upload, which tells the test the upload URL
of the page. Then the test sends its own multipart request with the file name
it wants to check.
"""

import http.client
import re
import shutil
from collections.abc import Callable, Generator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, Request, Route, expect

AUDIO = Path(__file__).parent.parent / "fixtures" / "sample_short.mp3"


def _is_upload(request: Request) -> bool:
    # NiceGUI can fall back from its websocket to HTTP polling, which also sends POST
    # requests. Only the upload is a multipart form.
    content_type = request.headers.get("content-type", "")
    return request.method == "POST" and content_type.startswith("multipart/form-data")


def _upload_path(page: Page, server: str) -> str:
    """Open the page and return the path its uploader posts to. The upload of the
    browser is aborted before it is sent, so the server never receives it."""

    def abort_upload(route: Route) -> None:
        if _is_upload(route.request):
            route.abort()
        else:
            route.continue_()

    page.goto(server)
    page.route("**/*", abort_upload)
    with page.expect_event("requestfailed", _is_upload, timeout=30_000) as aborted:
        page.locator("input[type=file]").set_input_files(AUDIO)
        page.get_by_role("button", name="Start").click()
    url = urlsplit(aborted.value.url)
    return f"{url.path}?{url.query}" if url.query else url.path


def _send(server: str, path: str, filename: str, content: bytes) -> int:
    """Post one file. The given name is written into the request unchanged."""
    boundary = "----aTrainTestBoundary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    url = urlsplit(server)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=60)
    try:
        connection.request(
            "POST",
            path,
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        return connection.getresponse().status
    finally:
        connection.close()


@pytest.fixture
def new_folders(atrain_user_dir: Path) -> Generator[Callable[[], set[Path]], None, None]:
    """A function that returns the archive folders created since the test began. The
    fixture deletes them after the test. The server and its user folder are shared with
    the other tests in this directory. test_stop.py expects an empty archive."""
    transcripts = atrain_user_dir / "transcriptions"
    before = set(transcripts.glob("*"))

    def created() -> set[Path]:
        return set(transcripts.glob("*")) - before

    yield created
    for folder in created():
        shutil.rmtree(folder, ignore_errors=True)


def _files(atrain_user_dir: Path) -> set[Path]:
    return {path for path in atrain_user_dir.rglob("*") if path.is_file()}


def test_wrong_extension_is_rejected_on_the_server(
    atrain_server: str, page: Page, new_folders: Callable[[], set[Path]]
) -> None:
    path = _upload_path(page, atrain_server)

    assert _send(atrain_server, path, "notes.txt", b"just some notes\n") == 200

    expect(
        page.get_by_text("Incorrect input. Please check file, model and language.", exact=True)
    ).to_be_visible(timeout=30_000)
    assert not new_folders(), "the rejected upload left a folder"


@pytest.mark.parametrize("filename", ["../../../evil.mp3", "..\\..\\evil.mp3", "/etc/evil.mp3"])
def test_path_parts_in_the_file_name_are_dropped(
    atrain_server: str,
    atrain_user_dir: Path,
    page: Page,
    new_folders: Callable[[], set[Path]],
    filename: str,
) -> None:
    """NiceGUI removes path parts from the file name before the upload handler of aTrain
    runs. aTrain_core cleans the name again (tests/core/test_output_steps.py). This test
    checks the result of both in the running app."""
    path = _upload_path(page, atrain_server)
    before_files = _files(atrain_user_dir)

    assert _send(atrain_server, path, filename, AUDIO.read_bytes()) == 200

    expect(page.get_by_text("We finished the transcription!")).to_be_visible(timeout=120_000)
    (archive_folder,) = new_folders()
    # The folder name is the timestamp, a hyphen and the first seven characters of the
    # file name. A second folder with the same name in the same minute ends in -2, a
    # third in -3.
    assert re.fullmatch(r"\d+-evil\.mp(-\d+)?", archive_folder.name)
    assert "filename: evil.mp3" in (archive_folder / "metadata.txt").read_text(encoding="utf-8")
    new_files = _files(atrain_user_dir) - before_files
    assert all(archive_folder in file.parents for file in new_files)


@pytest.mark.usefixtures("new_folders")
def test_html_in_a_file_name_is_shown_as_text(atrain_server: str, page: Page) -> None:
    filename = "<img src=x onerror=window.injected=1>.mp3"
    path = _upload_path(page, atrain_server)

    assert _send(atrain_server, path, filename, AUDIO.read_bytes()) == 200

    expect(page.get_by_text("We finished the transcription!")).to_be_visible(timeout=120_000)
    page.goto(f"{atrain_server}/archive")
    expect(page.get_by_text(filename, exact=True)).to_be_visible()
    assert page.locator("img[src=x]").count() == 0
    assert page.evaluate("window.injected") is None
