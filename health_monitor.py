"""Windows diagnostics. Never change system volume, mute, or output device."""
from __future__ import annotations

import ctypes as ct
import logging
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

LOG = logging.getLogger("spotify_alarm")


def power_status():
    class Power(ct.Structure):
        _fields_ = [("ac", ct.c_ubyte), ("flags", ct.c_ubyte), ("percent", ct.c_ubyte),
                    ("saving", ct.c_ubyte), ("remaining", ct.c_uint32), ("full", ct.c_uint32)]

    status = Power()
    if sys.platform != "win32" or not ct.windll.kernel32.GetSystemPowerStatus(ct.byref(status)):
        return {"battery": None, "pluggedIn": None}
    return {"battery": status.percent if status.percent <= 100 else None,
            "pluggedIn": bool(status.ac) if status.ac in (0, 1) else None}


def output_status():
    """Read the default multimedia endpoint's mute, master level and peak meter."""
    if sys.platform != "win32":
        return "unknown"
    ole = ct.OleDLL("ole32")
    interfaces = []

    def guid(value):
        return ct.create_string_buffer(uuid.UUID(value).bytes_le)

    def invoke(obj, slot, types, *args):
        vtable = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        method = ct.WINFUNCTYPE(ct.HRESULT, ct.c_void_p, *types)(vtable[slot])
        method(obj, *args)

    def activate(iid):
        obj = ct.c_void_p()
        invoke(device, 3, [ct.c_void_p, ct.c_uint, ct.c_void_p, ct.c_void_p],
               guid(iid), 23, None, ct.byref(obj))
        interfaces.append(obj)
        return obj

    initialized = False
    try:
        ole.CoInitializeEx(None, 0)
        initialized = True
        enumerator, device = ct.c_void_p(), ct.c_void_p()
        ole.CoCreateInstance(guid("bcde0395-e52f-467c-8e3d-c4579291692e"), None, 1,
                             guid("a95664d2-9614-4f35-a746-de8db63617e6"), ct.byref(enumerator))
        interfaces.append(enumerator)
        invoke(enumerator, 4, [ct.c_int, ct.c_int, ct.c_void_p], 0, 1, ct.byref(device))
        interfaces.append(device)
        volume = activate("5cdf2c82-841e-4546-9722-0cf74078229a")
        muted, level = ct.c_int(), ct.c_float()
        invoke(volume, 15, [ct.c_void_p], ct.byref(muted))
        invoke(volume, 9, [ct.c_void_p], ct.byref(level))
        if muted.value or level.value <= 0:
            return "muted"
        meter = activate("c02216f6-8c67-4b5b-9d00-d008e73e0064")
        peak = ct.c_float()
        for _ in range(20):
            invoke(meter, 3, [ct.c_void_p], ct.byref(peak))
            if peak.value > 0.0001:
                return "signal"
            time.sleep(0.1)
        return "silent"
    except OSError:
        LOG.warning("Windows output meter unavailable.", exc_info=True)
        return "unknown"
    finally:
        for obj in reversed(interfaces):
            table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
            ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(table[2])(obj)
        if initialized:
            ct.windll.ole32.CoUninitialize()


def sound_alarm():
    import winsound
    path = Path(os.environ["WINDIR"]) / "Media" / "Alarm01.wav"
    for _ in range(3):
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)


def notify(message):
    """Show a short Windows notification; never put cloud text into a command."""
    if sys.platform != "win32":
        return
    script = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
$icon.Icon = [System.Drawing.SystemIcons]::Warning
$icon.Visible = $true
try {
    $icon.ShowBalloonTip(8000, 'Devotional alarm', $env:ALARM_NOTICE, [System.Windows.Forms.ToolTipIcon]::Warning)
    Start-Sleep -Seconds 9
} finally { $icon.Dispose() }
"""
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                         creationflags=subprocess.CREATE_NO_WINDOW,
                         env={**os.environ, "ALARM_NOTICE": message[:220]},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        LOG.warning("Could not show Windows notification.", exc_info=True)
