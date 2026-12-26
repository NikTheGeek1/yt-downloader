from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from downloader import eject, gui, usb


def test_desktop_folder_and_redirect(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    redirected = tmp_path / "OneDrive/Desktop"
    monkeypatch.setattr(gui, "known_folder", lambda *args: redirected)
    original = tmp_path / "Desktop/youtube-downloader/τραγούδια"
    assert gui.default_folder() == redirected / "youtube-downloader/τραγούδια"
    original.mkdir(parents=True)
    assert gui.default_folder() == original


@pytest.fixture
def removal(monkeypatch):
    drive = Mock(root=Path("E:/"))
    monkeypatch.setattr(eject, "disk_node", Mock(return_value=4))
    monkeypatch.setattr(eject, "storage_parent", Mock(return_value=5))
    monkeypatch.setattr(eject, "request_removal", Mock())
    monkeypatch.setattr(eject.time, "sleep", Mock())
    monkeypatch.setattr(eject.os, "listdrives", Mock(return_value=[]), raising=False)
    return drive


def test_wait_for_drive_to_disappear(removal):
    eject.os.listdrives.side_effect = [[str(removal.root)], []]
    eject.safely_remove(removal)
    eject.request_removal.assert_called_once_with(5)
    assert removal.check.call_count == 2
    assert eject.os.listdrives.call_count == 2


def test_no_false_success_if_still_attached(removal):
    eject.os.listdrives.return_value = [str(removal.root)]
    with pytest.raises(eject.EjectFailed):
        eject.safely_remove(removal)


def test_swapped_volume_never_ejected(removal):
    removal.check.side_effect = [None, usb.DriveChanged()]
    with pytest.raises(usb.DriveChanged):
        eject.safely_remove(removal)
    eject.request_removal.assert_not_called()


def test_veto_does_not_force_eject(removal):
    eject.request_removal.side_effect = eject.EjectFailed()
    with pytest.raises(eject.EjectFailed):
        eject.safely_remove(removal)
    eject.request_removal.assert_called_once()
    eject.os.listdrives.assert_not_called()


@pytest.mark.parametrize(
    "parent, removable", [("PCI\\SLOT", True), ("USB\\VID_0123", False), ("USB\\VID_0123", True)]
)
def test_eject_only_removable_usb_parent(parent, removable):
    cm = Mock()
    cm.CM_Get_Parent.side_effect = lambda out, *_: setattr(out._obj, "value", 42)
    cm.CM_Get_Device_IDW.side_effect = lambda _, name, *_args: setattr(name, "value", parent)
    cm.CM_Get_DevNode_Status.side_effect = lambda out, *_: setattr(
        out._obj, "value", eject.DN_REMOVABLE if removable else 0
    )
    with patch.object(eject.c, "windll", SimpleNamespace(cfgmgr32=cm), create=True):
        if removable and parent.startswith("USB"):
            assert eject.storage_parent(10) == 42
        else:
            with pytest.raises(eject.EjectFailed):
                eject.storage_parent(10)
