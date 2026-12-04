import pytest

pytest_plugins = ["nicegui.testing.user_plugin"]


@pytest.fixture(autouse=True)
def _fake_sleep_lock(monkeypatch):
    # keep_awake() would take the real OS sleep lock; wakepy reads this variable on each activation.
    monkeypatch.setenv("WAKEPY_FAKE_SUCCESS", "1")
