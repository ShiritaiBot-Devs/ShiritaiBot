"""Read one active accessibility subtree in batches, without caching its contents."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from importlib import import_module


@dataclass(slots=True)
class Item:
    name: str
    role: str
    flags: int
    interfaces: set[str]
    children: list[str]
    bounds: tuple[int, int, int, int] | None = None
    actions: list[str] | None = None
    live_children: int = 0
    static_text: str | None = None
    fallback_name: str | None = None

    def has(self, flag) -> bool:
        return bool(self.flags & (1 << int(flag)))


def cache_rows(table, descriptions=None):
    """Read the fixed CacheItem signature without unpacking every nested variant."""
    for i in range(table.n_children()):
        field = table.get_child_value(i).get_child_value
        node, parent, flags = field(0), field(2), field(9)
        if descriptions is not None and not field(6).get_string():
            descriptions[node.get_child_value(1).get_string()] = field(8).get_string()
        if flags.n_children() != 2:
            raise ValueError("state set")
        yield (
            (node.get_child_value(0).get_string(), node.get_child_value(1).get_string()),
            (parent.get_child_value(0).get_string(), parent.get_child_value(1).get_string()),
            field(3).get_int32(),
            field(4).get_int32(),
            field(5).get_strv(),
            field(6).get_string(),
            field(7).get_uint32(),
            (flags.get_child_value(0).get_uint32(), flags.get_child_value(1).get_uint32()),
        )


def subtree(
    rows, owner: str, root: str, api, *, only_showing=False, hybrid=False, live_gaps=False
) -> dict[str, Item]:
    """GetItems can include unrelated windows or a partially populated cache."""
    items = {}
    links = defaultdict(dict)
    inconsistent = set()
    for ref, parent, index, count, interfaces, name, role, flags in rows:
        if ref[0] != owner or parent[0] != owner:
            continue
        # Chromium retains detached objects with this sentinel parent and
        # index. They have no place in an active window's child sequence.
        if parent[1] == "/org/a11y/atspi/null" and index == -1:
            continue
        path = ref[1]
        if len(flags) != 2:
            return {}
        # A stale sibling elsewhere in the application must not disable
        # batching for the selected window. An affected visible parent
        # is walked in full, never resolved by choosing a duplicate.
        if path in items:
            return {}
        if index in links[parent[1]]:
            if not live_gaps:
                return {}
            inconsistent.add(parent[1])
        links[parent[1]][index] = path
        items[path] = count, name, role, flags, interfaces
    pending, found = [root], {}
    while pending:
        path = pending.pop()
        if path in found or path not in items:
            return {}
        count, name, role, flags, interfaces = items[path]
        item = Item(
            name,
            api.Role(role).value_nick,
            flags[0] | (flags[1] << 32),
            {i.removeprefix("org.a11y.atspi.") for i in interfaces},
            [],
        )
        found[path] = item
        # The live Chromium walker never descends through a hidden node.
        # Virtual lists can have missing rows *below* such a node. Validate
        # every visible parent strictly, including its hidden child slots.
        if (
            only_showing
            and path != root
            and (
                not item.has(api.StateType.SHOWING)
                or not item.has(api.StateType.VISIBLE)
                or item.has(api.StateType.DEFUNCT)
            )
        ):
            continue
        children = links[path]
        if path in inconsistent:
            if not hybrid or path == root or not 0 < count <= 1200:
                return {}
            item.live_children = count
            continue
        if (
            hybrid
            and path != root
            and 0 < count <= 1200
            and len(children) < count
            and (not children or (live_gaps and all(0 <= i < count for i in children)))
        ):
            # Virtual lists can omit some (or all) children in GetItems.
            # Discard the complete branch below this parent and read *every*
            # child live. Never splice live nodes into cached indices.
            item.live_children = count
            continue
        if len(children) != count or children.keys() != set(range(count)):
            return {}
        item.children = [children[i] for i in range(count)]
        pending.extend(item.children)
    return found


class DirectBus:
    """Optional system dbus-python binding. Scope every reply to the selected process."""

    def __init__(self, address):
        self.error = import_module("dbus.exceptions").DBusException
        self.message = import_module("dbus.lowlevel").MethodCallMessage
        loop = import_module("dbus.mainloop.glib").DBusGMainLoop()
        try:
            self.bus = import_module("dbus.bus").BusConnection(address, mainloop=loop)
        except self.error as exc:
            raise OSError from exc

    def rows(self, owner, pid, descriptions):
        actual = self.bus.call_blocking(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            "s",
            (owner,),
            timeout=0.3,
        )
        if actual != pid:
            return
        request = self.message(
            owner,
            "/org/a11y/atspi/cache",
            "org.a11y.atspi.Cache",
            "GetItems",
        )
        request.set_auto_start(False)
        reply = self.bus.send_message_with_reply_and_block(request, 0.35)
        if (
            reply.get_sender() != owner
            or reply.get_type() != 2
            or reply.get_signature() != "a((so)(so)(so)iiassusau)"
        ):
            return
        rows = reply.get_args_list()[0]
        if len(rows) > 4096:
            return
        total = 0
        for node, _, parent, index, count, interfaces, name, role, desc, flags in rows:
            total += len(name) + len(desc) + len(node[1]) + len(parent[1])
            if total > 1_000_000 or len(interfaces) > 64 or len(flags) != 2:
                raise ValueError("cache size")
            if not name:
                descriptions[str(node[1])] = str(desc)
            yield (
                (str(node[0]), str(node[1])),
                (str(parent[0]), str(parent[1])),
                int(index),
                int(count),
                interfaces,
                str(name),
                int(role),
                flags,
            )

    def request(self, owner, path, interface, method, params, accept):
        message = self.message(owner, path, "org.a11y.atspi." + interface, method)
        message.set_auto_start(False)
        if params is not None:
            signature, values = params
            message.append(*values, signature=signature)

        def received(reply):
            if reply.get_sender() != owner or reply.get_type() != 2:
                accept("", None)
                return
            signature = reply.get_signature()
            accept(signature, reply.get_args_list()[0] if signature else None)

        try:
            self.bus.send_message_with_reply(message, received, 0.35, True)
        except self.error as exc:
            raise OSError from exc


class Batch:
    """Reuse the bus connection only. All answers belong to one observation."""

    def __init__(self):
        gio = import_module("gi.repository.Gio")
        self.glib = import_module("gi.repository.GLib")
        self.flags = gio.DBusCallFlags.NO_AUTO_START
        session = gio.bus_get_sync(gio.BusType.SESSION, None)
        address = session.call_sync(
            "org.a11y.Bus",
            "/org/a11y/bus",
            "org.a11y.Bus",
            "GetAddress",
            None,
            None,
            self.flags,
            300,
            None,
        ).unpack()[0]
        try:
            self.direct = DirectBus(address)
        except (ImportError, AttributeError, OSError, RuntimeError):
            self.direct = None
        flags = gio.DBusConnectionFlags
        self.bus = gio.DBusConnection.new_for_address_sync(
            address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None
        )

    def subscribe(self, owner, notify):
        """Subscribe on the private accessibility bus, scoped to one application."""
        gio = import_module("gi.repository.Gio")

        def changed(_bus, sender, _path, _interface, member, args):
            if sender != owner:
                return
            focus = (
                member == "StateChanged"
                and args.n_children() > 0
                and args.get_child_value(0).get_type_string() == "s"
                and args.get_child_value(0).get_string() == "focused"
            )
            notify(focus=focus)

        subscription = self.bus.signal_subscribe(
            owner,
            "org.a11y.atspi.Event.Object",
            None,
            None,
            None,
            gio.DBusSignalFlags.NONE,
            changed,
        )
        try:
            self.bus.call_sync(
                "org.a11y.atspi.Registry",
                "/org/a11y/atspi/registry",
                "org.a11y.atspi.Registry",
                "RegisterEvent",
                self.glib.Variant("(sass)", ("object", [], owner)),
                None,
                self.flags,
                300,
                None,
            )
        except Exception:
            self.bus.signal_unsubscribe(subscription)
            raise
        return subscription

    def rows(self, owner, pid, descriptions):
        actual = self.bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            self.glib.Variant("(s)", (owner,)),
            None,
            self.flags,
            300,
            None,
        )
        if actual.unpack() != (pid,):
            return ()
        reply = self.bus.call_sync(
            owner,
            "/org/a11y/atspi/cache",
            "org.a11y.atspi.Cache",
            "GetItems",
            None,
            None,
            self.flags,
            350,
            None,
        )
        if (
            reply.get_type_string() != "(a((so)(so)(so)iiassusau))"
            or reply.get_size() > 3_000_000
            or reply.get_child_value(0).n_children() > 4096
        ):
            return ()
        return cache_rows(reply.get_child_value(0), descriptions)

    def read(self, reader, window, pid: int, *, background=False) -> dict[str, Item]:
        owner = window.app.bus_name
        if not owner.startswith(":"):
            return {}
        # A session can have more than one accessibility bus. Bind the D-Bus
        # name to the exact process already selected by the native driver.
        descriptions = {}
        if self.direct:
            try:
                rows = list(self.direct.rows(owner, pid, descriptions))
            except self.direct.error:
                self.direct = None
                return {}
        else:
            rows = self.rows(owner, pid, descriptions)
        items = subtree(
            rows,
            owner,
            window.path,
            reader.api,
            only_showing=reader.chromium,
            hybrid=reader.chromium,
            live_gaps=reader.chromium,
        )
        if not items or len(items) > 1200:
            return {}
        frame = items[window.path]
        if not frame.has(reader.api.StateType.ACTIVE) and not (
            background and frame.has(reader.api.StateType.VISIBLE)
        ):
            return {}
        pending = 0

        def request(path, item, interface, method, params, index: int | str = 0):
            nonlocal pending

            def accept(signature, value):
                nonlocal pending
                pending -= 1
                if method == "GetText" and signature == "s" and value and len(value) <= 1200:
                    item.static_text = str(value)
                elif method == "GetRelationSet" and signature == "a(ua(so))" and not value:
                    item.fallback_name = descriptions.get(index)
                elif method == "GetExtents" and signature == "(iiii)":
                    item.bounds = tuple(map(int, value))
                elif method == "GetActions" and signature == "a(sss)":
                    item.actions = [str(row[0]) for row in value[:8]]
                elif method == "GetName" and item.actions is not None:
                    if signature == "s" and isinstance(index, int):
                        item.actions[index] = str(value)
                    else:
                        item.actions = None

            def received(connection, result, _data):
                try:
                    reply = connection.call_finish(result)
                except reader.api_error:
                    accept("", None)
                    return
                field = reply.get_child_value(0) if reply.n_children() == 1 else None
                if field is None:
                    accept("", None)
                else:
                    accept(field.get_type_string(), field.unpack())

            pending += 1
            if self.direct:
                self.direct.request(owner, path, interface, method, params, accept)
            else:
                arg = self.glib.Variant("(" + params[0] + ")", params[1]) if params else None
                self.bus.call(
                    owner,
                    path,
                    "org.a11y.atspi." + interface,
                    method,
                    arg,
                    None,
                    self.flags,
                    350,
                    None,
                    received,
                    None,
                )
            while pending >= 64:
                reader.context.iteration(True)

        args = ("u", (int(reader.screen),))
        first_action = ("i", (0,))
        text_range = ("ii", (0, 1200))
        for path, item in items.items():
            if not item.has(reader.api.StateType.VISIBLE) or not (
                reader.gtk4 or item.has(reader.api.StateType.SHOWING)
            ):
                continue
            if (
                reader.chromium
                and item.role in {"text", "static", "paragraph"}
                and "Text" in item.interfaces
                and not item.has(reader.api.StateType.EDITABLE)
            ):
                # A bounded read of non-editable text only. Focused fields
                # still require a fresh length and the exact raw contents.
                request(path, item, "Text", "GetText", text_range)
            for interface, method, params in (
                ("Component", "GetExtents", args),
                ("Action", "GetActions", None),
            ):
                if interface not in item.interfaces:
                    continue
                if interface == "Action" and (
                    item.role in reader.actions or item.has(reader.api.StateType.EDITABLE)
                ):
                    # Reader.describe already knows these roles. Fetching
                    # Action and GetName would not affect their capabilities.
                    continue
                if interface == "Action" and reader.chromium:
                    # Chromium exposes clickAncestor for passive descendants.
                    # Its empty GetActions triples otherwise require another
                    # GetName for every context-menu and scroll action.
                    item.actions = [""]
                    request(path, item, interface, "GetName", first_action)
                else:
                    request(path, item, interface, method, params)
        while pending:
            reader.context.iteration(True)
        if reader.chromium:
            for path, item in items.items():
                if (
                    not item.name
                    and path in descriptions
                    and (
                        item.role in reader.actions
                        or item.has(reader.api.StateType.EDITABLE)
                        or (item.actions and item.actions[0] != "clickAncestor")
                    )
                ):
                    request(path, item, "Accessible", "GetRelationSet", None, path)
                if item.actions and item.actions[0] != "clickAncestor":
                    # A real button or an unfamiliar action needs the full
                    # set, including scroll/keyboard semantics for row checks.
                    item.actions = None
                    request(path, item, "Action", "GetActions", None)
        while pending:
            reader.context.iteration(True)
        # Some toolkits populate GetActions with empty triples while providing
        # actual action names via GetName. Don't silently drop clickable rows.
        for path, item in items.items():
            for i, name in enumerate(item.actions or ()):
                if not name:
                    request(path, item, "Action", "GetName", ("i", (i,)), i)
        while pending:
            reader.context.iteration(True)
        return items
