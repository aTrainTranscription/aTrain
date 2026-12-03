"""Stop a transcription in the real app, then transcribe again (#393).

The stop button kills the worker and shuts down NiceGUI's thread pool. Unit
tests cannot show this: `run.tear_down` does nothing under pytest, but the
server here runs outside it.
"""

import os
import subprocess
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

FIXTURES = Path(__file__).parent.parent / "fixtures"


@pytest.fixture(scope="session")
def tiny_model(atrain_user_dir: Path) -> None:
    env = {**os.environ, "ATRAIN_USER_DIR": str(atrain_user_dir)}
    subprocess.run(["aTrain_core", "load", "tiny"], env=env, check=True, timeout=600)


def _start(page: Page, audio: Path) -> None:
    page.goto(page.url)
    page.locator("input[type=file]").set_input_files(audio)
    page.get_by_role("button", name="Start").click()


def test_transcription_works_after_stop(
    atrain_server: str, atrain_user_dir: Path, tiny_model: None, page: Page
) -> None:
    page.goto(atrain_server)
    working = page.get_by_text("We are working on it!")

    _start(page, FIXTURES / "wer_lagarde.mp3")  # 15 min, still running when stopped
    expect(page.get_by_text("Task 2/2:")).to_be_visible(timeout=120_000)
    page.get_by_role("button", name="stop").click()
    expect(working).to_be_hidden(timeout=30_000)
    transcripts = atrain_user_dir / "transcriptions"
    assert not list(transcripts.glob("*")), "the stopped run left its folder"

    # Before the fix the upload of a small file was never written and this
    # run ended in "Check file & path".
    _start(page, FIXTURES / "sample_short.mp3")
    expect(page.get_by_text("We finished the transcription!")).to_be_visible(timeout=120_000)
    assert list(transcripts.glob("*/transcription.txt"))
