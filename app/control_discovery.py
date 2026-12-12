
# app/control_discovery.py

import ctypes
from pywinauto import Desktop


def get_active_window_controls():
    hwnd = ctypes.windll.user32.GetForegroundWindow()

    desktop = Desktop(backend="uia")
    window = desktop.window(handle=hwnd)

    result = {
        "window": window.window_text(),
        "handle": hwnd,
        "controls": [],
        "total_discovered": 0,
        "errors": []
    }

    try:
        # Discover all descendants exposed by the UIA provider
        elements = window.descendants()

        result["total_discovered"] = len(elements)

        for index, element in enumerate(elements):
            try:
                info = element.element_info
                rect = element.rectangle()

                result["controls"].append({
                    "id": index,
                    "name": info.name,
                    "control_type": info.control_type,
                    "class_name": info.class_name,
                    "automation_id": info.automation_id,
                    "framework_id": getattr(
                        info, "framework_id", None
                    ),
                    "process_id": info.process_id,
                    "native_handle": info.handle,
                    "visible": element.is_visible(),
                    "enabled": element.is_enabled(),
                    "rectangle": {
                        "left": rect.left,
                        "top": rect.top,
                        "right": rect.right,
                        "bottom": rect.bottom
                    }
                })

            except Exception as e:
                result["errors"].append({
                    "element_id": index,
                    "error": str(e)
                })

    except Exception as e:
        result["errors"].append({
            "error": str(e)
        })

    return result



from pywinauto import Desktop


def get_open_windows():
    desktop = Desktop(backend="uia")
    windows = []

    for window in desktop.windows():
        try:
            if not window.is_visible():
                continue

            rect = window.rectangle()

            windows.append({
                "handle": window.handle,
                "title": window.window_text(),
                "class_name": window.element_info.class_name,
                "process_id": window.element_info.process_id,
                "rectangle": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom
                }
            })

        except Exception:
            continue

    return windows


from pywinauto import Desktop


def get_window_controls(hwnd: int):
    desktop = Desktop(backend="uia")
    window = desktop.window(handle=hwnd)

    if not window.exists():
        return {
            "error": "Window not found",
            "controls": []
        }

    controls = []
    elements = window.descendants()

    for index, element in enumerate(elements):
        try:
            info = element.element_info
            rect = element.rectangle()

            controls.append({
                "id": index,
                "name": info.name,
                "control_type": info.control_type,
                "class_name": info.class_name,
                "automation_id": info.automation_id,
                "enabled": element.is_enabled(),
                "visible": element.is_visible(),
                "rectangle": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom
                },
                "supported_patterns": get_supported_patterns(element),
            })

        except Exception:
            continue

    return {
        "window": window.window_text(),
        "handle": hwnd,
        "total_discovered": len(elements),
        "controls": controls
    }


def get_supported_patterns(element):
    patterns = {}

    pattern_names = [
        "invoke",
        "value",
        "text",
        "selection_item",
        "toggle",
        "expand_collapse",
        "selection",
        "scroll",
        "range_value"
    ]

    for name in pattern_names:
        try:
            pattern = getattr(element, f"iface_{name}")
            patterns[name] = pattern is not None
        except Exception:
            patterns[name] = False

    return patterns
