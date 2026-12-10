import sys
from pathlib import Path

from aTrain.utils.synced_folder import in_onedrive


def test_in_onedrive(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("OneDrive", raising=False)
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    monkeypatch.setenv("OneDriveCommercial", r"c:\users\ana\onedrive - uni graz")  # case differs
    assert in_onedrive(Path(r"C:\Users\ana\OneDrive - Uni Graz\Documents\aTrain"))
    assert not in_onedrive(Path(r"C:\Users\ana\OneDrive - Uni Graz2\aTrain"))
    assert not in_onedrive(Path(r"C:\Users\ana\Documents\aTrain"))
    assert in_onedrive(Path(r"C:\Users\ana\Local\..\OneDrive - Uni Graz\Documents\aTrain"))
    assert not in_onedrive(Path(r"C:\Users\ana\OneDrive - Uni Graz\..\Documents\aTrain"))
    monkeypatch.setattr(sys, "platform", "linux")
    assert not in_onedrive(Path(r"C:\Users\ana\OneDrive - Uni Graz\Documents\aTrain"))
