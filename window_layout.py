"""
Window layout helper: arranges browser windows in a compact grid on screen
so windows do not overlap each other.

Chrome's --window-position / --window-size flags use logical (DPI-scaled) pixels,
so the physical work area is divided by the system DPI scale factor.
"""
import json
import math
import os
import sys

DEFAULT_W = 600
DEFAULT_H = 480
MIN_W = 420
MIN_H = 340
GAP = 4
MAX_COLS = 4


def _work_area_dip():
    """Returns usable screen work area (left, top, width, height) in logical px excluding taskbar."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            rect = wintypes.RECT()
            user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0)
            try:
                scale = user32.GetDpiForSystem() / 96.0
            except Exception:
                scale = 1.0
            if not (scale > 0):
                scale = 1.0
            top = rect.top / scale
            left = rect.left / scale
            height = (rect.bottom - rect.top) / scale
            width = (rect.right - rect.left) / scale
            if width > 0 and height > 0:
                return (int(left), int(top), int(width), int(height))
        except Exception:
            pass
    return (0, 0, 1366, 728)


def compute_layout(count):
    """Returns [(x, y, w, h), ...] for `count` windows arranged in a grid."""
    count = max(1, int(count))
    left, top, area_w, area_h = _work_area_dip()
    h = DEFAULT_H
    w = DEFAULT_W
    cols = max(1, min(MAX_COLS, count, (area_w + GAP) // (w + GAP)))
    if (cols * (w + GAP)) - GAP > area_w:
        w = max(MIN_W, ((area_w + GAP) // cols) - GAP)
    rows = -((-count) // cols)
    if (rows * (h + GAP)) - GAP > area_h:
        h = max(MIN_H, ((area_h + GAP) // rows) - GAP)
    max_rows = max(1, (area_h + GAP) // (h + GAP))
    slots = []
    for i in range(count):
        row = (i // cols) % max_rows
        col = i % cols
        slots.append((left + (col * (w + GAP)), top + (row * (h + GAP)), w, h))
    return slots


def apply_default_zoom(profile_dir, percent=90):
    """Sets default page zoom in Chrome Preferences before launching Chrome."""
    try:
        level = math.log(percent / 100.0) / math.log(1.2)
        default_dir = os.path.join(profile_dir, "Default")
        os.makedirs(default_dir, exist_ok=True)
        prefs_path = os.path.join(default_dir, "Preferences")
        data = {}
        if os.path.exists(prefs_path):
            try:
                with open(prefs_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data.setdefault("partition", {}).setdefault("default_zoom_level", {})["x"] = level
        with open(prefs_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return True
    except Exception:
        return False
