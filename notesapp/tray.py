"""StatusNotifierItem + dbusmenu over D-Bus (GTK4 has no tray API)."""
import os

from gi.repository import Gio, GLib

XML = """<node>
<interface name="org.kde.StatusNotifierItem">
 <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
 <property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
 <property name="IconName" type="s" access="read"/><property name="ItemIsMenu" type="b" access="read"/>
 <property name="Menu" type="o" access="read"/>
 <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
 <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
</interface>
<interface name="com.canonical.dbusmenu">
 <property name="Version" type="u" access="read"/><property name="Status" type="s" access="read"/>
 <method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
  <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
 <method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
  <arg type="a(ia{sv})" direction="out"/></method>
 <method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
  <arg type="u" direction="in"/></method>
 <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
</interface></node>"""


class Tray:
    def __init__(self, items, activate):
        """items: [(label, callback)]"""
        self.items, self.activate = items, activate
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        for path, iface in zip(("/StatusNotifierItem", "/MenuBar"), node.interfaces):
            self.bus.register_object(path, iface, self._call, self._prop, None)
        Gio.bus_watch_name_on_connection(self.bus, "org.kde.StatusNotifierWatcher",
                                         Gio.BusNameWatcherFlags.NONE, self._register, None)

    def _register(self, *_):
        self.bus.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                      "RegisterStatusNotifierItem", GLib.Variant("(s)", (self.bus.get_unique_name(),)),
                      None, Gio.DBusCallFlags.NONE, -1, None, None)

    def _prop(self, _bus, _sender, _path, iface, name):
        if iface == "com.canonical.dbusmenu":
            return GLib.Variant("u", 3) if name == "Version" else GLib.Variant("s", "normal")
        if name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if name == "Menu":
            return GLib.Variant("o", "/MenuBar")
        return GLib.Variant("s", {"Category": "ApplicationStatus", "Id": "notesapp", "Title": "Notes",
                                  "Status": "Active", "IconName": "local.notesapp.App"}[name])

    def _props(self, i):
        return {"label": GLib.Variant("s", self.items[i - 1][0])} if i else \
            {"children-display": GLib.Variant("s", "submenu")}

    def _call(self, _bus, _sender, _path, _iface, method, params, inv):
        if method in ("Activate", "SecondaryActivate"):
            self.activate()
            inv.return_value(None)
        elif method == "GetLayout":
            kids = [GLib.Variant("(ia{sv}av)", (i, self._props(i), [])) for i in range(1, len(self.items) + 1)]
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (1, (0, self._props(0), kids))))
        elif method == "GetGroupProperties":
            ids = params.unpack()[0] or range(len(self.items) + 1)
            inv.return_value(GLib.Variant("(a(ia{sv}))", ([(i, self._props(i)) for i in ids
                                                           if 0 <= i <= len(self.items)],)))
        elif method == "AboutToShow":
            inv.return_value(GLib.Variant("(b)", (False,)))
        elif method == "Event":
            i, kind = params.unpack()[:2]
            inv.return_value(None)
            if kind == "clicked" and 0 < i <= len(self.items):
                self.items[i - 1][1]()
