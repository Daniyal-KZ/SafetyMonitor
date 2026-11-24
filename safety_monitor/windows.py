"""Placement shared by the application's secondary windows."""

import sys


def center_window(window, parent):
    """Center a CTk window over its owner, keeping it on that monitor."""
    parent = parent.winfo_toplevel()
    window.update_idletasks()
    scale = window._get_window_scaling()
    width = round(window._current_width * scale)
    height = round(window._current_height * scale)
    left, top = parent.winfo_vrootx(), parent.winfo_vrooty()
    right = left + parent.winfo_vrootwidth()
    bottom = top + parent.winfo_vrootheight()
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                        ('work', wintypes.RECT), ('flags', wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        monitor = user32.MonitorFromWindow(parent.winfo_id(), 2)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            left, top, right, bottom = info.work.left, info.work.top, info.work.right, info.work.bottom

    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    x = max(left, min(x, right - width - 16))
    y = max(top, min(y, bottom - height - 40))
    # Positions are physical pixels in CTk; only the window size is DPI scaled.
    window.geometry(f'+{x}+{y}')
