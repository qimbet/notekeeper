import json
import mimetypes
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit  # noqa: E402

from . import config, text as T  # noqa: E402
from .pipeline import Pipeline  # noqa: E402
from .repo import NoteError, Repo, from_claude, read  # noqa: E402
from .tray import Tray  # noqa: E402

APP_ID = os.environ.get("NOTESAPP_ID", "local.notesapp.App")
BUILD = Path(__file__).resolve().parent.parent          # build/ holds notesapp/ and web/
PROJECT = Path(os.environ.get("NOTESAPP_PROJECT", BUILD.parent))
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp"}


def trash(path):
    Gio.File.new_for_path(path).trash(None)


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.win = self.web = None
        self.ready = False
        self.pending = []      # events waiting for the page
        self.open_ref = None   # note in the editor

    # ---------- startup and command line
    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()
        self.data = config.data_dir()
        self.repo = Repo(config.notes_root(), self.data, trash=trash)
        self.pipeline = Pipeline(self.repo, emit=lambda *a: GLib.idle_add(self.emit_js, *a),
                                 is_open=lambda rel: rel == self.open_ref,
                                 enabled=lambda: self.ui.get("ai", True))
        self.ui = load_json(self.data / "ui.json", {})
        self.restart_state = None
        self.build_window()
        action = Gio.SimpleAction.new("restart", None)
        action.connect("activate", lambda *a: self.send("restart", {}))
        self.add_action(action)
        Tray([("Show window", self.show), ("Quit", lambda: self.flush("quit"))], self.show)
        self.pipeline.start()

    def do_command_line(self, cmdline):
        args = cmdline.get_arguments()[1:]
        cwd = cmdline.get_cwd() or os.getcwd()
        flags = {a for a in args if a.startswith("--")}
        rest = [a for a in args if not a.startswith("--")]
        if "--quit" in flags:
            self.flush("quit")
        elif "--relink" in flags:
            self.relink(rest, cwd)
        elif "--capture" in flags:
            self.send("capture", {})
            self.show()
        elif rest:
            try:
                self.send("open", {"ref": self.ref_for(rest[0], cwd)})
            except (NoteError, OSError) as e:
                self.send("status", f"Cannot open: {e}")
            self.show()
        elif "--restarted" in flags:
            self.restore()
        elif "--background" not in flags:
            self.show()
        return 0

    def ref_for(self, arg, cwd):
        u = urlparse(arg)
        if u.scheme == "notes":
            path = parse_qs(u.query).get("path", [""])[0]
            if u.netloc != "open" or not os.path.isabs(path):
                raise NoteError("Bad notes:// link")
            rel = self.repo.import_file(path)
            self.pipeline.note_closed(rel)
            return rel
        if u.scheme == "file":
            arg = unquote(u.path)
        path = os.path.normpath(os.path.join(cwd, arg))
        if not os.path.isfile(path):
            raise NoteError(f"No such file: {path}")
        rel = self.repo.rel(path)
        if not rel and from_claude(path):
            rel = self.repo.import_file(path)
            self.pipeline.note_closed(rel)
        return rel or path

    def relink(self, paths, cwd):
        rels = [self.repo.rel(os.path.join(cwd, p)) for p in paths] if paths else self.repo.all()
        for rel in filter(None, rels):
            self.repo.db.enqueue(rel, "link", force=True)
        self.pipeline.kick()

    # ---------- window
    def build_window(self):
        ctx = WebKit.WebContext.get_default()
        ctx.register_uri_scheme("notesapp", self.serve_app)
        ctx.register_uri_scheme("notesfile", self.serve_file)
        sec = ctx.get_security_manager()
        sec.register_uri_scheme_as_secure("notesapp")
        sec.register_uri_scheme_as_cors_enabled("notesapp")  # for the theme module and palette
        manager = WebKit.UserContentManager()
        manager.register_script_message_handler_with_reply("api", None)
        manager.connect("script-message-with-reply-received::api", self.on_message)
        self.web = WebKit.WebView(user_content_manager=manager, web_context=ctx)
        settings = self.web.get_settings()
        settings.set_javascript_can_access_clipboard(True)
        settings.set_enable_write_console_messages_to_stdout(True)
        self.web.connect("decide-policy", self.on_policy)
        self.web.connect("context-menu", lambda *a: False)
        self.web.connect("web-process-terminated", lambda *a: self.reload_page())
        size = load_json(self.data / "window.json", {})
        self.win = Gtk.ApplicationWindow(application=self, title="Notes", icon_name=APP_ID,
                                         default_width=size.get("width", 1300), default_height=size.get("height", 850))
        if size.get("maximized"):
            self.win.maximize()
        self.win.set_child(self.web)
        self.win.connect("close-request", self.on_close)
        self.web.load_uri("notesapp://app/index.html")

    def reload_page(self):
        self.ready = False
        self.web.load_uri("notesapp://app/index.html")

    def serve_app(self, request):
        path = request.get_path().lstrip("/")
        root = (BUILD / "web").resolve()
        if path.startswith("theme/"):  # read live, so palette edits need no rebuild
            root, path = (PROJECT.parent / "seasonal-theme").resolve(), path.removeprefix("theme/")
        self.serve(request, (root / path).resolve(), lambda p: root in p.parents)

    def serve_file(self, request):
        p = Path(unquote(request.get_path())).resolve()
        self.serve(request, p, lambda p: p.suffix.lower() in IMAGE_EXTS)

    def serve(self, request, path, allowed):
        try:
            if not allowed(path):
                raise OSError("not allowed")
            data = path.read_bytes()
        except OSError as e:
            request.finish_error(GLib.Error(str(e)))
            return
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        request.finish(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)), len(data), mime)

    def on_policy(self, _web, decision, kind):
        if kind == WebKit.PolicyDecisionType.RESPONSE:
            return False
        uri = decision.get_navigation_action().get_request().get_uri()
        if uri.startswith("notesapp://app/") and kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        decision.ignore()
        return True

    def show(self):
        self.win.set_visible(True)
        self.win.present()
        self.web.grab_focus()
        self.pipeline.kick()  # "delay until the app is next opened"

    def on_close(self, *_):
        self.save_window()
        self.flush("hide")
        return True

    def save_window(self):
        if self.win.get_visible():
            w, h = self.win.get_default_size()
            (self.data / "window.json").write_text(json.dumps(
                {"width": w, "height": h, "maximized": self.win.is_maximized()}))

    def flush(self, then):
        """Ask the page to save and close the note, then hide or quit."""
        if self.ready:
            self.emit_js("flush", {"then": then})
        else:
            self.finish(then)

    def finish(self, then):
        if then == "quit":
            self.save_window()
            self.quit()
        else:
            self.win.set_visible(False)

    # ---------- bridge
    def send(self, name, data):
        if self.ready:
            self.emit_js(name, data)
        else:
            self.pending.append((name, data))

    def emit_js(self, name, data):
        if self.ready:
            js = f"window.notesapp.event({json.dumps(name)}, {json.dumps(data)})"
            self.web.evaluate_javascript(js, -1, None, None, None, None, None)
        elif name == "status":
            self.pending.append((name, data))
        return False

    def on_message(self, _manager, value, reply):
        try:
            msg = json.loads(value.to_string())
            out = {"ok": getattr(self, "api_" + msg["method"])(*msg.get("args", []))}
        except Exception as e:  # report to the page instead of losing it
            out = {"error": str(e) or type(e).__name__}
        reply.return_value(value.get_context().evaluate(json.dumps(json.dumps(out)), -1))
        return True

    # ---------- API used by the page
    def api_init(self):
        self.ready = True
        self.open_ref = None
        pending, self.pending = self.pending, []
        for name, data in pending:
            GLib.idle_add(self.emit_js, name, data)
        return {"ui": self.ui, "home": str(Path.home())}

    def api_list(self, query, sort, only, hide):
        return self.repo.list(query, sort, only, hide)

    def api_tags(self):
        return self.repo.tags()

    def api_open(self, ref, count=True):
        note = self.repo.load(ref)
        external = os.path.isabs(ref)
        self.open_ref = ref
        if not external and count:
            self.repo.touched(ref)
        row = {} if external else self.repo.db.get(ref)
        return dict(note, tags=self.note_tags(ref), external=external, linkOff=bool(row.get("link_off")))

    def note_tags(self, ref):
        return self.repo.tags_for(ref, self.repo.path(ref).read_text(encoding="utf-8"))

    def api_read(self, ref):
        return dict(self.repo.load(ref), tags=self.note_tags(ref)) if self.repo.path(ref).exists() else None

    def api_set_tags(self, ref, tags):
        self.repo.db.set_tags(ref, tags)

    def api_save(self, ref, body, sep, related, base_body, base_related, crlf):
        out = self.repo.save(ref, body, sep, related, base_body, base_related, crlf)
        if out["conflict"]:
            self.emit_js("status", f"The file also changed on disk. That version was saved to {out['conflict']}")
        return out

    def api_close(self, ref, changed):
        self.open_ref = None
        if os.path.isabs(ref) or not self.repo.path(ref).exists():
            return
        if self.repo.discard_if_empty_capture(ref):
            return
        if changed:
            self.repo.db.bump(ref, "edited")
        self.pipeline.note_closed(ref)

    def api_done(self, then):
        self.finish(then)

    def api_capture(self):
        return self.repo.capture()

    def api_link_off(self, ref, off):
        self.repo.db.set(ref, link_off=int(off))
        if off:
            self.repo.db.q("DELETE FROM queue WHERE relpath=? AND job='link'", ref)

    def api_linking_notes(self, ref):
        return len(self.repo.linking_notes(ref))

    def api_rename(self, ref, name, update):
        new = self.repo.rename(ref, name, update)
        if self.open_ref == ref:
            self.open_ref = new
        return new

    def api_delete(self, ref):
        self.repo.delete(ref)
        if self.open_ref == ref:
            self.open_ref = None

    def api_associated(self, ref):
        return self.repo.associated(ref)

    def api_follow(self, href, current):
        """A clicked preview link: returns a note to open, or handles it here."""
        u = urlparse(href)
        if u.scheme in ("http", "https", "mailto"):
            Gtk.UriLauncher.new(href).launch(self.win, None, None)
            return None
        if u.scheme not in ("", "wiki"):
            raise NoteError(f"Not opening {u.scheme}: links")
        target = unquote(href[5:] if u.scheme == "wiki" else href).split("#")[0]
        if not target:
            return None
        if os.path.isabs(current):
            path = os.path.normpath(os.path.join(os.path.dirname(current), target))
            for p in (path, path + ".md"):
                if os.path.isfile(p) and os.path.splitext(p)[1].lower() in (".md", ".txt"):
                    return self.repo.rel(p) or p
        else:
            found = T.resolve(target, self.repo.all(), current)
            if found:
                return found
        raise NoteError(f"No note found for {target}")

    def api_copy_path(self, ref):
        Gdk.Display.get_default().get_clipboard().set(str(self.repo.path(ref)))

    def api_reveal(self, ref):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.repo.path(ref)))) \
            .open_containing_folder(self.win, None, None)

    def api_ui(self, state):
        turned_on = state.get("ai", True) and not self.ui.get("ai", True)
        self.ui = state
        (self.data / "ui.json").write_text(json.dumps(state))
        if turned_on:
            self.pipeline.kick()

    # ---------- restart
    def api_restart(self, state):
        self.save_window()
        state["visible"] = self.win.get_visible()
        (self.data / "restart.json").write_text(json.dumps(state))
        log = open(self.data / "restart-build.log", "w")
        build = subprocess.Popen([str(PROJECT / "build.sh")], stdout=log, stderr=subprocess.STDOUT)
        GLib.child_watch_add(GLib.PRIORITY_DEFAULT, build.pid, self.after_build)

    def after_build(self, _pid, status):
        if status:
            state = load_json(self.data / "restart.json", {})
            state["failed"] = True
            (self.data / "restart.json").write_text(json.dumps(state))
        launcher = str(PROJECT / "bin" / "notesapp")
        subprocess.Popen(["sh", "-c", 'while kill -0 "$1" 2>/dev/null; do sleep 0.1; done; exec "$2" --restarted',
                          "sh", str(os.getpid()), launcher], start_new_session=True)
        self.flush("quit")

    def restore(self):
        path = self.data / "restart.json"
        state = load_json(path, {})
        path.unlink(missing_ok=True)
        if state.get("ref"):
            self.send("open", {"ref": state["ref"], "restore": state})
        if state.get("failed"):
            self.send("status", "Restarted on the previous build: the build failed")
        if state.get("visible", True):
            self.show()


def main():
    GLib.set_prgname(APP_ID)
    return App().run(sys.argv)
