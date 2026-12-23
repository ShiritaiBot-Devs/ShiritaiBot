"""Detect standalone Alt/Option taps and holds without a keyboard hook."""

import asyncio
import ctypes
import sys
import time


def windows_state():
    if sys.platform != "win32":
        raise OSError("Windows required")

    class LastInputInfo(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint)]

    user = ctypes.WinDLL("user32")
    key = user.GetAsyncKeyState
    key.restype = ctypes.c_short
    info = LastInputInfo(ctypes.sizeof(LastInputInfo))

    def sample():
        alt = key(0x12) < 0
        # Exclude Alt+Tab, AltGr, and combinations with Shift/Ctrl/Win.
        chord = alt and any(key(vk) < 0 for vk in (0x09, 0x10, 0x11, 0x5B, 0x5C))
        if not user.GetLastInputInfo(ctypes.byref(info)):
            raise OSError("GetLastInputInfo failed")
        return alt, chord, info.tick

    return sample


def mac_state():
    quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    flags = quartz.CGEventSourceFlagsState
    flags.restype = ctypes.c_uint64
    count = quartz.CGEventSourceCounterForEventType
    count.restype = ctypes.c_uint32
    option = 1 << 19
    other = (1 << 17) | (1 << 18) | (1 << 20) | (1 << 23)  # Shift, Ctrl, Command, Fn

    def sample():
        # Combined session flags and aggregate key-down count, without key codes.
        state = flags(0)
        return bool(state & option), bool(state & other), count(0, 10)

    return sample


async def watch_double_alt(report):
    held = False
    try:
        if sys.platform == "win32":
            sample = windows_state()
        elif sys.platform == "darwin":
            sample = mac_state()
        else:
            report(doubleAltAvailable=False)
            return
        down, _, marker = sample()
        report(doubleAltAvailable=True)
        pressed = first = None
        while True:
            await asyncio.sleep(0.015)
            was_down, previous = down, marker
            down, chord, marker = sample()
            now = time.monotonic()
            # Windows' last-input timestamp also changes on Alt edges. A change
            # between edges indicates other input during or between the taps.
            other_input = marker != previous and (down == was_down or sys.platform == "darwin")
            if chord or (other_input and (not held or sys.platform == "darwin")):
                if held:
                    held = False
                    report(voiceHold="cancel")
                pressed = first = None
            elif down and not was_down:
                pressed = now
            elif was_down and not down:
                if held:
                    held = False
                    report(voiceHold="up")
                if pressed is None or now - pressed > 0.25:
                    first = None
                elif first is not None and now - first <= 0.45:
                    report(doubleAlt=True)
                    first = None
                else:
                    first = now
                pressed = None
            elif down and pressed is not None and not held and now - pressed >= 0.4:
                held = True
                first = None
                report(voiceHold="down")
    except (AttributeError, OSError):
        report(doubleAltAvailable=False)
    finally:
        if held:
            report(voiceHold="cancel")
