# SPDX-License-Identifier: GPL-3.0-or-later
"""Read just IOConsoleUsers from the IORegistry root."""
import ctypes as C
from functools import lru_cache
import plistlib


@lru_cache(maxsize=1)
def bindings():
    io = C.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, port, index = C.c_void_p, C.c_uint32, C.c_long
    for func, result, args in (
        (io.IORegistryGetRootEntry, port, [port]),
        (io.IORegistryEntryCreateCFProperty, ptr, [port, ptr, ptr, port]),
        (io.IOObjectRelease, C.c_int, [port]),
        (cf.CFStringCreateWithCString, ptr, [ptr, C.c_char_p, port]),
        (cf.CFPropertyListCreateData, ptr, [ptr, ptr, index, C.c_ulong, ptr]),
        (cf.CFDataGetLength, index, [ptr]),
        (cf.CFDataGetBytePtr, ptr, [ptr]),
        (cf.CFRelease, None, [ptr]),
    ):
        func.restype, func.argtypes = result, args
    return io, cf


def users():
    io, cf = bindings()
    root = io.IORegistryGetRootEntry(0)
    if not root:
        raise OSError("IORegistry root unavailable")
    key = value = data = None
    try:
        key = cf.CFStringCreateWithCString(None, b"IOConsoleUsers", 0x08000100)
        if key:
            value = io.IORegistryEntryCreateCFProperty(root, key, None, 0)
        if value:
            data = cf.CFPropertyListCreateData(None, value, 200, 0, None)
        if not data:
            raise OSError("IOConsoleUsers unavailable")
        size = cf.CFDataGetLength(data)
        buf = cf.CFDataGetBytePtr(data)
        if not buf or not 0 < size <= 4194304:
            raise ValueError("Invalid IOConsoleUsers data")
        rows = plistlib.loads(C.string_at(buf, size))
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("Invalid IOConsoleUsers rows")
        return rows
    finally:
        for obj in (data, value, key):
            if obj:
                cf.CFRelease(obj)
        io.IOObjectRelease(root)
