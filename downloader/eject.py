"""Ask Windows Plug and Play to safely remove the selected USB storage device."""

import ctypes as c
import os
import time
from uuid import UUID

GUID_DISK = UUID("53f56307-b6bf-11d0-94f2-00a0c91efb8b").bytes_le
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
DIGCF_PRESENT = 2
DIGCF_DEVICEINTERFACE = 16
DN_REMOVABLE = 0x4000


class EjectFailed(OSError):
    pass


class EjectTimeout(EjectFailed):
    pass


class Interface(c.Structure):
    _fields_ = [
        ("size", c.c_uint32),
        ("guid", c.c_byte * 16),
        ("flags", c.c_uint32),
        ("reserved", c.c_void_p),
    ]


class DeviceInfo(c.Structure):
    _fields_ = [
        ("size", c.c_uint32),
        ("guid", c.c_byte * 16),
        ("instance", c.c_uint32),
        ("reserved", c.c_void_p),
    ]


def device_number(path):
    """Match the volume and disk by device type and number, ignoring the partition."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = c.c_void_p
    raw = kernel.CreateFileW(path, 0, 3, None, 3, 0, None)
    if raw == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    handle = c.c_void_p(raw)
    try:
        number = (c.c_uint32 * 3)()
        size = c.c_uint32()
        if not kernel.DeviceIoControl(
            handle,
            IOCTL_STORAGE_GET_DEVICE_NUMBER,
            None,
            0,
            number,
            c.sizeof(number),
            c.byref(size),
            None,
        ):
            raise c.WinError(c.get_last_error())
        if size.value < c.sizeof(number) or number[1] == 0xFFFFFFFF:
            raise EjectFailed()
        return number[0], number[1]
    finally:
        kernel.CloseHandle(handle)


def disk_node(root):
    """Find the disk's DEVINST, closing all handles before requesting removal."""
    wanted = device_number(r"\\.\%s" % root.drive)
    setup = c.WinDLL("setupapi", use_last_error=True)
    setup.SetupDiGetClassDevsW.restype = c.c_void_p
    guid = c.create_string_buffer(GUID_DISK)
    raw = setup.SetupDiGetClassDevsW(guid, None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if raw == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    devices = c.c_void_p(raw)
    try:
        interface = Interface(c.sizeof(Interface))
        index = 0
        while setup.SetupDiEnumDeviceInterfaces(devices, None, guid, index, c.byref(interface)):
            index += 1
            info = DeviceInfo(c.sizeof(DeviceInfo))
            size = c.c_uint32()
            setup.SetupDiGetDeviceInterfaceDetailW(
                devices, c.byref(interface), None, 0, c.byref(size), None
            )
            if size.value < 8:
                continue
            detail = c.create_string_buffer(size.value)
            # SP_DEVICE_INTERFACE_DETAIL_DATA_W on x64 has cbSize 8 and path offset 4.
            c.c_uint32.from_buffer(detail).value = 8
            if not setup.SetupDiGetDeviceInterfaceDetailW(
                devices, c.byref(interface), detail, size.value, None, c.byref(info)
            ):
                continue
            try:
                if device_number(c.wstring_at(c.addressof(detail) + 4)) == wanted:
                    return info.instance
            except OSError:
                continue
    finally:
        setup.SetupDiDestroyDeviceInfoList(devices)
    raise EjectFailed()


def storage_parent(node):
    """Only target the direct, removable USB parent. Never walk up to a hub."""
    cm = c.windll.cfgmgr32
    parent = c.c_uint32()
    name = c.create_unicode_buffer(256)
    flags = c.c_uint32()
    problem = c.c_uint32()
    if (
        cm.CM_Get_Parent(c.byref(parent), node, 0)
        or cm.CM_Get_Device_IDW(parent, name, len(name), 0)
        or not name.value.upper().startswith("USB\\VID_")
        or cm.CM_Get_DevNode_Status(c.byref(flags), c.byref(problem), parent, 0)
        or not flags.value & DN_REMOVABLE
    ):
        raise EjectFailed()
    return parent.value


def request_removal(node):
    veto = c.c_uint32()
    name = c.create_unicode_buffer(260)
    result = c.windll.cfgmgr32.CM_Request_Device_EjectW(node, c.byref(veto), name, len(name), 0)
    if result:
        raise EjectFailed(veto.value or result, "Windows declined safe removal")


def safely_remove(drive):
    drive.check()
    node = disk_node(drive.root)
    parent = storage_parent(node)
    drive.check()
    request_removal(parent)
    for _ in range(50):
        if str(drive.root) not in os.listdrives():
            return
        time.sleep(0.1)
    raise EjectTimeout("Ejection timed out")
