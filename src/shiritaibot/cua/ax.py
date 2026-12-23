"""Read the frontmost macOS application's focused window using AXUIElement."""

from __future__ import annotations

from importlib import import_module

ACTIONS = {
    "AXButton",
    "AXMenuButton",
    "AXPopUpButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXLink",
    "AXTextField",
    "AXTextArea",
    "AXComboBox",
    "AXMenuItem",
    "AXTab",
    "AXDisclosureTriangle",
    "AXSwitch",
}
GROUPS = {"AXGroup", "AXRow", "AXList", "AXToolbar", "AXMenu", "AXSheet", "AXTabGroup"}


class Reader:
    def __init__(self):
        self.api = import_module("ApplicationServices")

    def events(self, window, notify):
        """Receive only change signals for the selected application."""
        api = self.api
        core = import_module("CoreFoundation")
        pid = window["pid"]

        def changed(_observer, _element, name, *_):
            notify(focus=name in {"AXFocusedUIElementChanged", "AXFocusedWindowChanged"})

        app = api.AXUIElementCreateApplication(pid)
        error, observer = api.AXObserverCreate(pid, changed, None)
        if error or not observer:
            return
        enabled = False
        for name in (
            "AXFocusedUIElementChanged",
            "AXFocusedWindowChanged",
            "AXValueChanged",
            "AXSelectedChildrenChanged",
            "AXTitleChanged",
            "AXLayoutChanged",
            "AXCreated",
            "AXUIElementDestroyed",
            "AXMoved",
            "AXResized",
        ):
            if not api.AXObserverAddNotification(observer, app, name, None):
                enabled = True
        if enabled:
            core.CFRunLoopAddSource(
                core.CFRunLoopGetCurrent(),
                api.AXObserverGetRunLoopSource(observer),
                core.kCFRunLoopDefaultMode,
            )
            core.CFRunLoopRun()

    def attr(self, node, name):
        error, value = self.api.AXUIElementCopyAttributeValue(node, name, None)
        return None if error else value

    def bounds(self, node):
        pos, size = self.attr(node, "AXPosition"), self.attr(node, "AXSize")
        if pos is None or size is None:
            return None
        ok, xy = self.api.AXValueGetValue(pos, self.api.kAXValueTypeCGPoint, None)
        valid, wh = self.api.AXValueGetValue(size, self.api.kAXValueTypeCGSize, None)
        return [*xy, *wh] if ok and valid else None

    def root(self, window):
        api = self.api
        if not api.AXIsProcessTrusted():
            return None
        self.app = api.AXUIElementCreateApplication(window["pid"])
        api.AXUIElementSetMessagingTimeout(self.app, 0.25)
        root = self.attr(self.app, "AXFocusedWindow")
        if not root or not self.attr(self.app, "AXFrontmost"):
            return None
        # Quartz can hide window titles without Screen Recording permission.
        # Match the focused AX window by process and geometry in screen points.
        rect = self.bounds(root)
        if rect and all(
            abs(n - window[k]) <= 2 for n, k in zip(rect, ("left", "top", "width", "height"))
        ):
            return root
        return None

    def is_modal(self, window):
        return self.attr(window, "AXModal") or self.attr(window, "AXSubrole") in {
            "AXDialog",
            "AXSystemDialog",
        }

    def children(self, node):
        return self.attr(node, "AXVisibleChildren") or self.attr(node, "AXChildren") or ()

    def describe(self, node):
        if self.attr(node, "AXHidden"):
            return None
        role = self.attr(node, "AXRole")
        subrole = self.attr(node, "AXSubrole")
        if role == "AXSecureTextField" or subrole == "AXSecureTextField":
            return {"private": True}
        if subrole in {"AXDialog", "AXSystemDialog"}:
            return {"modal": True}
        actionable = role in ACTIONS
        if not actionable and role in {"AXImage", "AXGroup", "AXStaticText", "AXRow"}:
            error, names = self.api.AXUIElementCopyActionNames(node, None)
            actionable = not error and "AXPress" in (names or ())
        if not actionable and role not in GROUPS | {
            "AXStaticText",
            "AXHeading",
            "AXValueIndicator",
        }:
            return {}
        name = self.attr(node, "AXTitle") or self.attr(node, "AXDescription")
        if not name and actionable:
            label = self.attr(node, "AXTitleUIElement")
            if label and self.attr(label, "AXRole") == "AXStaticText":
                name = self.attr(label, "AXValue")
            name = name or self.attr(node, "AXPlaceholderValue") or self.attr(node, "AXHelp")
        state = {}
        value = self.attr(node, "AXValue")
        if role in {"AXCheckBox", "AXRadioButton", "AXSwitch"} and value is not None:
            state["checked"] = {0: "false", 1: "true"}.get(value, "mixed")
        for key, attr in (("selected", "AXSelected"), ("expanded", "AXExpanded")):
            flag = self.attr(node, attr)
            if flag is not None:
                state[key] = str(bool(flag)).lower()
        if self.attr(node, "AXFocused"):
            state["focused"] = "true"
        if role in {"AXTextField", "AXTextArea", "AXComboBox"}:
            error, editable = self.api.AXUIElementIsAttributeSettable(node, "AXValue", None)
            if not error and editable:
                state["editable"] = "true"
                if not isinstance(value, str):
                    state["value_unavailable"] = "true"
        return {
            "id": self.attr(node, "AXIdentifier"),
            "role": role,
            "name": name,
            "value": value if isinstance(value, str) else "",
            "disabled": self.attr(node, "AXEnabled") == 0,
            "state": state,
            "group": role in GROUPS,
            "actionable": actionable,
            "bounds": self.bounds(node),
        }

    def hit(self, node, x, y):
        error, current = self.api.AXUIElementCopyElementAtPosition(self.app, x, y, None)
        if not error:
            for _ in range(40):
                if not current:
                    break
                if current == node:
                    return True
                current = self.attr(current, "AXParent")
        return False
