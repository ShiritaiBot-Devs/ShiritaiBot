"""Read the foreground Win32 client's UI Automation control view."""

from __future__ import annotations

import ctypes
import os
from importlib import import_module
from pathlib import Path

ACTIONS = {
    "Button",
    "CheckBox",
    "ComboBox",
    "Edit",
    "Hyperlink",
    "ListItem",
    "MenuItem",
    "RadioButton",
    "SplitButton",
    "TabItem",
    "TreeItem",
    "DataItem",
    "HeaderItem",
}
GROUPS = {"Group", "Pane", "List", "ToolBar", "DataItem", "ListItem", "Menu", "Window", "Tab"}


class Reader:
    def __init__(self):
        self.gui = import_module("win32gui")
        self.proc = import_module("win32process")
        user = getattr(ctypes, "WinDLL")("user32")
        user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        client = import_module("comtypes.client")
        setattr(client, "gen_dir", None)  # Keep the generated library wrapper in memory.
        dll = Path(os.environ["SystemRoot"]) / "System32" / "UIAutomationCore.dll"
        self.api = client.GetModule(str(dll))
        self.automation = client.CreateObject(
            self.api.CUIAutomation, interface=self.api.IUIAutomation
        )
        self.walker = self.automation.ControlViewWalker
        self.raw = self.automation.RawViewWalker
        self.roles = {
            int(getattr(self.api, key)): key[4:-13]
            for key in dir(self.api)
            if key.startswith("UIA_") and key.endswith("ControlTypeId")
        }

    def events(self, window, notify):
        """Process-scoped WinEvents. The callback never fetches names or input."""
        from ctypes import wintypes as wt

        user = getattr(ctypes, "WinDLL")("user32")
        callback = getattr(ctypes, "WINFUNCTYPE")(
            None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD
        )
        handle = window["handle"]

        @callback
        def changed(_hook, _event, hwnd, *_):
            if hwnd and (hwnd == handle or self.gui.IsChild(handle, hwnd)):
                notify(focus=_event == 0x8005)  # EVENT_OBJECT_FOCUS

        hook = user.SetWinEventHook
        hook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, callback, wt.DWORD, wt.DWORD, wt.DWORD]
        hook.restype = wt.HANDLE
        # OBJECT_CREATE through OBJECT_VALUECHANGE, out of context, only this PID.
        token = hook(0x8000, 0x800E, None, changed, window["pid"], 0, 0)
        if token:
            try:
                self.gui.PumpMessages()
            finally:
                user.UnhookWinEvent(wt.HANDLE(token))

    def root(self, window):
        hwnd = window["handle"]
        if (
            self.gui.GetForegroundWindow() != hwnd
            or self.proc.GetWindowThreadProcessId(hwnd)[1] != window["pid"]
        ):
            return None
        root = self.automation.ElementFromHandle(hwnd)
        if root and root.CurrentProcessId == window["pid"]:
            return root
        return None

    def is_modal(self, window):
        return self.prop(window, "IsWindowPatternAvailable") and self.prop(window, "WindowIsModal")

    def children(self, node):
        walker = self.walker
        child = walker.GetFirstChildElement(node)
        if not child and self.roles.get(node.CurrentControlType) in {
            "Custom",
            "Pane",
            "Group",
            "Window",
        }:
            # Some owner-drawn controls are only present in Raw View. Never
            # merge overlapping traversals or infer a click from text alone.
            walker = self.raw
            child = walker.GetFirstChildElement(node)
        while child:
            yield child
            child = walker.GetNextSiblingElement(child)

    def prop(self, node, key):
        return node.GetCurrentPropertyValue(getattr(self.api, "UIA_" + key + "PropertyId"))

    def describe(self, node):
        if node.CurrentIsOffscreen:
            return None
        if node.CurrentIsPassword:
            return {"private": True}
        role = self.roles.get(node.CurrentControlType, "Custom")
        actionable = role in ACTIONS
        if role in {"Image", "Custom", "Text", "Pane"}:
            actionable = any(
                self.prop(node, "Is" + pattern + "PatternAvailable")
                for pattern in ("Invoke", "Toggle", "SelectionItem", "ExpandCollapse")
            )
        if not actionable and role not in GROUPS | {"Text", "StatusBar", "Document"}:
            return {}
        name = node.CurrentName
        if actionable and not name:
            label = node.CurrentLabeledBy
            name = (
                label.CurrentName if label and not label.CurrentIsPassword else ""
            ) or node.CurrentHelpText
            if not name and self.prop(node, "IsLegacyIAccessiblePatternAvailable"):
                name = self.prop(node, "LegacyIAccessibleName")
        state = {}
        if node.CurrentHasKeyboardFocus:
            state["focused"] = "true"
        value = ""
        if role == "Edit" and self.prop(node, "IsValuePatternAvailable"):
            if not self.prop(node, "ValueIsReadOnly"):
                state["editable"] = "true"
            value = self.prop(node, "ValueValue")
            if not isinstance(value, str):
                state["value_unavailable"] = "true"
        if actionable:
            if self.prop(node, "IsTogglePatternAvailable"):
                toggle = int(self.prop(node, "ToggleToggleState"))
                state["checked"] = {0: "false", 1: "true"}.get(toggle, "mixed")
            if self.prop(node, "IsSelectionItemPatternAvailable"):
                state["selected"] = str(bool(self.prop(node, "SelectionItemIsSelected"))).lower()
            if self.prop(node, "IsExpandCollapsePatternAvailable"):
                expanded = self.prop(node, "ExpandCollapseExpandCollapseState")
                if expanded in (0, 1):
                    state["expanded"] = str(expanded == 1).lower()
        rect = node.CurrentBoundingRectangle
        return {
            "id": list(node.GetRuntimeId() or []),
            "role": role,
            "name": name,
            "value": value,
            "disabled": not node.CurrentIsEnabled,
            "actionable": actionable,
            "group": role in GROUPS,
            "state": state,
            "bounds": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top],
        }

    def hit(self, node, x, y):
        from ctypes.wintypes import POINT

        current = self.automation.ElementFromPoint(getattr(self.api, "tagPOINT", POINT)(x, y))
        for _ in range(40):
            if not current:
                break
            if self.automation.CompareElements(current, node):
                return True
            current = self.raw.GetParentElement(current)
        return False
