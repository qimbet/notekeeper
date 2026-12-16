"""Drive the real window. Run with tests/e2e.sh (hidden display, temp notes, fake claude)."""
import json
import os
import sys
from pathlib import Path

from notesapp.app import App, WebKit
from gi.repository import GLib

ROOT = Path(os.environ["NOTES_ROOT"])
SHOTS = Path(os.environ["SHOTS"])
failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail!r}"), flush=True)
    if not cond:
        failures.append(name)


JS = """
window.$t = {
  q: s => document.querySelector(s),
  cm: () => document.querySelector('#body .cm-content'),
  key(k, extra = {}, target) {
    (target || document.activeElement).dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true, cancelable: true, ...extra}));
  },
  type: s => document.execCommand('insertText', false, s),
  ex(cmd) { this.cm().focus(); this.key(':', {}, this.cm()); const i = this.q('.cm-vim-panel input');
    i.value = cmd; this.key('Enter', {keyCode: 13}, i); },
  item: rel => [...document.querySelectorAll('#notes > li')].find(l => l.dataset.rel === rel),
};
1
"""


def script(app):
    def js(code):
        out = []

        def done(web, res, _):
            try:
                out.append(web.evaluate_javascript_finish(res).to_string())
            except GLib.Error as e:
                out.append(f"JSERR {e.message}")
        app.web.evaluate_javascript(code, -1, None, None, None, done, None)
        while not out:
            yield 20
        return out[0]

    def shot(name):
        out = []
        app.web.get_snapshot(WebKit.SnapshotRegion.VISIBLE, WebKit.SnapshotOptions.NONE, None,
                             lambda w, r, _: out.append(w.get_snapshot_finish(r)), None)
        while not out:
            yield 50
        out[0].save_to_png(str(SHOTS / f"{name}.png"))

    yield 2500
    yield from js(JS)
    text = lambda rel: (ROOT / rel).read_text()
    season = yield from js("document.documentElement.dataset.season || 'none'")
    check("seasonal theme loaded", season != "none", season)
    check("list shows notes", (yield from js("document.querySelectorAll('#notes > li').length")) == "3")

    yield from js("$t.item('alpha.md').click()")
    yield 800
    check("opens a note", (yield from js("$t.q('#name').textContent")) == "alpha.md")
    check("drawer closed", (yield from js("$t.q('#related').hidden + ' ' + $t.q('#related-toggle').textContent"))
          == "true ▴ Claude's links · 1 link")
    check("fields split", (yield from js("$t.q('#title').value + '|' + $t.cm().innerText.split('\\n')[0]")) == "Alpha|Math: $E=mc^2$")
    yield 1500
    check("untouched note not rewritten", text("alpha.md") == os.environ["ALPHA"])

    yield from js("$t.cm().focus(); $t.key('G'); $t.key('o'); 1")
    yield 200
    yield from js("$t.type('typed line')")
    yield from js("$t.key('j'); $t.type('j'); $t.key('k'); 1")  # as real typing: j lands, k removes it
    yield 300
    yield 1500
    check("insert + autosave", "typed line\n" in text("alpha.md"), text("alpha.md"))
    mode = yield from js("$t.q('#body .cm-fat-cursor') ? 'normal' : 'insert'")
    check("jk leaves insert", mode == "normal" and "jk" not in text("alpha.md"), (mode, text("alpha.md")))
    check("related kept at foot", text("alpha.md").endswith("\n\n## Related\n- [[beta]]\n"), text("alpha.md"))

    check("no latex rendering", (yield from js("!$t.q('#render .katex') && $t.q('#render').textContent.includes('$E=mc^2$')")) == "true")
    yield from js("[...document.querySelectorAll('#notes > li')].find(l => l.dataset.rel === 'alpha.md').querySelector('.expand').click()")
    yield 600
    assoc = yield from js("$t.q('.assoc').textContent")
    check("expand lists associated", "Beta" in assoc, assoc)
    yield from js("$t.q('#related-toggle').click()")
    yield 700
    yield from shot("main")

    yield from js("$t.ex('q')")
    yield 3000
    check(":q closes", (yield from js("$t.q('#name').textContent")) == "No note open")
    check(":q goes to list", (yield from js("document.activeElement.id")) == "search")
    check("linker wrote Related", "[[gamma]] — test reason" in text("alpha.md"), text("alpha.md"))
    check("edit counted", app.repo.db.get("alpha.md")["edited"] == 1)

    app.send("capture", {})
    yield 1200
    focus = "document.activeElement.id || document.activeElement.className"
    check("capture starts in the title", (yield from js(focus)) == "title")
    yield from js("$t.key('Tab')")
    check("tab goes to tags", (yield from js(focus)) == "taglist")
    yield from js("$t.key('Tab')")
    yield 200
    check("tab goes to body, inserting", (yield from js("$t.cm().contains(document.activeElement) && !$t.q('#body .cm-fat-cursor')")) == "true")
    yield from js("$t.type('a captured thought')")
    yield 200
    yield from js("$t.key('t', {ctrlKey: true}, $t.cm())")
    check("ctrl-t returns to tags", (yield from js(focus)) == "taglist")
    yield from js("const f = $t.q('#taglist'); f.value = 'idea, Big Plan'; f.oninput(); 1")
    yield 1500
    yield from js("$t.key('Escape', {keyCode: 27}, $t.cm()); $t.ex('wq')")
    yield 3500
    check("capture named", (ROOT / "Fake Title.md").exists(), sorted(p.name for p in ROOT.iterdir()))
    got = text("Fake Title.md")
    check("title on disk, tags not", got.startswith("# Fake Title\n\na captured thought") and "#idea" not in got, got)
    check("tags in database, renamed with the note", app.repo.db.tags("Fake Title.md") == ["idea", "Big-Plan"], app.repo.db.tags("Fake Title.md"))

    app.send("capture", {})
    yield 1200
    yield from js("const h = $t.q('#title'); h.value = 'My Own Name'; h.oninput(); 1")
    yield from js("const g = $t.q('#taglist'); g.value = 'live'; g.oninput(); 1")
    row = yield from js("const li = $t.q('#notes > li.current'); li.querySelector('.title').textContent + '|' + li.querySelector('.tags').textContent + '|' + li.textContent.includes('./')")
    check("list follows typing, no path", row == "My Own Name|#live|false", row)
    yield 200
    yield from js("$t.ex('q')")
    yield 2500
    check("own title is kept", (ROOT / "My Own Name.md").exists() and text("My Own Name.md").startswith("# My Own Name\n"),
          sorted(p.name for p in ROOT.iterdir()))

    yield from js("$t.item('gamma.md').click()")
    yield 700
    yield from js("$t.cm().focus(); $t.key('G', {}, $t.cm()); $t.key('o', {}, $t.cm()); 1")
    yield 200
    yield from js("$t.type('before ctrl-n'); $t.key('n', {ctrlKey: true}, $t.cm()); 1")
    yield 1500
    new = yield from js("$t.q('#name').textContent")
    check("ctrl-n saves the last note", "before ctrl-n" in text("gamma.md"), text("gamma.md"))
    check("ctrl-n opens a new note", new.startswith("20") and (ROOT / new).exists(), new)
    check("new note starts in the title", (yield from js("document.activeElement.id")) == "title")
    yield from js("$t.key('n', {ctrlKey: true}, $t.cm()); 1")
    yield 1500
    check("empty note is dropped on the next ctrl-n", not (ROOT / new).exists()
          or (yield from js("$t.q('#name').textContent")) == new)
    yield from js("$t.key('Escape', {keyCode: 27}, $t.cm()); $t.ex('q')")
    yield 1500

    (ROOT / "tagged.md").write_text("#project #measurements\n# Tagged\n")
    (ROOT / "old.md").write_text("# Old\n#legacy\n\nbody\n")
    yield from js("$t.q('#search').oninput(); 1")
    yield 700
    yield from js("$t.item('old.md').click()")
    yield 900
    got = yield from js("$t.q('#taglist').value + '|' + $t.cm().innerText.trim() + '|' + $t.q('#render').textContent.includes('#legacy')")
    check("old tag line read as tags, hidden", got == "legacy|body|false" and text("old.md") == "# Old\n#legacy\n\nbody\n", got)
    yield from js("const o = $t.q('#taglist'); o.value = 'legacy, more'; o.oninput(); 1")
    yield 1800
    check("old tag line moved out on change", text("old.md") == "# Old\n\nbody\n" and app.repo.db.tags("old.md") == ["legacy", "more"], text("old.md"))
    yield from js("$t.ex('q')")
    yield 2000
    (ROOT / "old.md").unlink()
    listed = "[...document.querySelectorAll('#notes > li')].map(l => l.dataset.rel).join()"
    yield from js("$t.q('#tags').click()")
    yield 700
    yield from js("$t.q('#tag-menu [data-tag=project] .only').click()")
    yield 900
    widths = yield from js("[...$t.q('#tag-menu [data-tag=project]').querySelectorAll('button')].map(b => b.offsetWidth >= 64).join()")
    check("only/hide are wide", widths == "true,true", widths)
    check("tag only", (yield from js(listed)) == "tagged.md")
    yield from shot("tags")
    yield from js("$t.q('#tag-menu [data-tag=project] .hide').click()")
    yield 900
    shown = yield from js(listed)
    check("tag hide", "tagged.md" not in shown and "beta.md" in shown, shown)
    yield from js("$t.q('#tag-menu [data-tag=project] .hide').click()")
    yield 900
    check("tag cleared", "tagged.md" in (yield from js(listed)))
    yield from js("$t.q('#tags').click()")
    yield 300
    yield from js("$t.q('#tags').click()")
    yield 700
    yield from js("$t.q('#tag-menu [data-tag=project] .only').click()")
    yield 700
    yield from js("$t.q('#tags-clear').click()")
    yield 700
    got = yield from js("$t.q('#tags').textContent + '|' + document.querySelectorAll('#notes > li[data-rel]').length")
    check("x clears tag filters", got.startswith("Filter index by tags ▾|") and not got.endswith("|1"), got)
    yield from shot("tagclear")
    yield from js("$t.q('#tags').click()")
    yield from js("$t.q('#body .cm-content').focus(); $t.key('f', {ctrlKey: true}, $t.cm()); 1")
    got = yield from js("document.activeElement.id")
    check("ctrl-f jumps to search", got == "search", got)
    (ROOT / "steady.md").write_text("start\n")
    yield from js("$t.q('#search').oninput(); 1")
    yield 700
    yield from js("$t.item('steady.md').click()")
    yield 900
    yield from js("$t.cm().focus(); $t.key('G', {}, $t.cm()); $t.key('o', {}, $t.cm()); 1")
    yield from js("$t.type('word ')")
    yield 300  # well inside the 1 s pause
    check("saves at a space", "word " in text("steady.md"), text("steady.md"))
    for _ in range(24):  # a key every 0.5 s, so the 1 s pause never happens
        yield from js("$t.type('x')")
        yield 500
    check("saves during non-stop typing", "xxxxx" in text("steady.md"), text("steady.md"))
    yield from js("$t.key('Escape', {keyCode: 27}, $t.cm()); $t.ex('q')")
    yield 2500
    (ROOT / "steady.md").unlink()
    yield from js("$t.q('#new').click()")
    yield 1200
    got = yield from js("document.activeElement.id + '|' + $t.q('#title').value")
    check("new note button", got == "title|", got)
    yield from shot("newbutton")
    yield from js("$t.ex('q')")
    yield 2000
    (ROOT / "tagged.md").unlink()

    yield from js("const s = $t.q('#search'); s.value = 'thought'; s.oninput(); 1")
    yield 700
    found = yield from js("[...document.querySelectorAll('#notes > li')].map(l => l.dataset.rel || l.textContent).join()")
    check("body search", found == "In the body,Fake Title.md", found)
    (ROOT / "g1.md").write_text("#zebra\n# Plain\n")
    (ROOT / "zebra.md").write_text("x\n")
    (ROOT / "g2.md").write_text("a zebra\n")
    yield from js("const z = $t.q('#search'); z.value = 'zebra'; z.oninput(); 1")
    yield 700
    found = yield from js("[...document.querySelectorAll('#notes > li')].map(l => l.dataset.rel || l.textContent).join()")
    check("three groups", found == "In the title,zebra.md,In the tags,g1.md,In the body,g2.md", found)
    yield from shot("search")
    app.repo.trash = os.unlink  # the temporary folder has no trash
    delete = "$t.item('g2.md').querySelector('.delete')"
    yield from js(delete + ".click()")
    yield 500
    label = yield from js(delete + ".textContent")
    check("first click only asks", label == "Confirm deletion?" and (ROOT / "g2.md").exists(), label)
    width = yield from js(delete + ".offsetLeft + ',' + " + delete + ".offsetTop")
    yield from js(delete + ".onmouseleave()")
    check("leaving disarms", (yield from js(delete + ".textContent")) == "Delete")
    check("button does not move", (yield from js(delete + ".offsetLeft + ',' + " + delete + ".offsetTop")) == width, width)
    yield from js(delete + ".click()")
    fit = yield from js("const a = $t.item('g2.md').querySelector('.actions'), b = [...a.children]; (new Set(b.map(x => x.offsetTop)).size) + ',' + (a.scrollWidth <= a.clientWidth) + ',' + b.every(x => x.scrollWidth <= x.clientWidth)")
    check("actions fit one row", fit == "1,true,true", fit)
    yield from shot("actions")
    yield from js(delete + ".click(); 1")
    yield 900
    check("double click deletes", not (ROOT / "g2.md").exists() and (yield from js("$t.q('#dialog').open")) == "false")
    for f in ("g1.md", "zebra.md"):
        (ROOT / f).unlink()
    yield from js("$t.q('#clear').click(); $t.key('2', {ctrlKey: true}, document.body); $t.key('3', {ctrlKey: true}, document.body); $t.key('1', {ctrlKey: true}, document.body); 1")
    yield 400
    state = yield from js("['list','editor','preview'].map(i => $t.q('#'+i).classList.contains('collapsed')).join()")
    check("one pane stays open", state == "false,true,true", state)
    rails = yield from js("[...document.querySelectorAll('.rail.shown')].map(r => r.offsetWidth).join()")
    check("collapsed bars are wide", rails == "40,40", rails)
    yield from shot("rails")
    yield from js("$t.key('2', {ctrlKey: true}, document.body); $t.key('3', {ctrlKey: true}, document.body); 1")

    yield from js("$t.item('beta.md').querySelector('.actions button:nth-child(3)').click()")
    yield 600
    yield from js("$t.q('#dlg-input').value = 'delta'; $t.q('#dlg-ok').click(); 1")
    yield 1200
    check("rename rewrites links", (ROOT / "delta.md").exists() and "[[delta]]" in text("alpha.md"), text("alpha.md"))

    yield from js("$t.item('gamma.md').click()")
    yield 600
    yield from js("$t.q('#link-off').click()")
    yield 500
    check("link toggle stored", app.repo.db.get("gamma.md")["link_off"] == 1)
    app.win.close()
    yield 1000
    check("closing hides window", not app.win.get_visible())
    app.show()
    yield 800
    check("shows again", app.win.get_visible())

    (Path(os.environ["XDG_DATA_HOME"]) / "notesapp" / "restart.json").write_text(
        json.dumps({"ref": "alpha.md", "cursor": 9, "scroll": 0, "failed": True}))
    opens = app.repo.db.get("alpha.md")["opened"]
    app.restore()
    yield 1500
    check("restart reopens note", (yield from js("$t.q('#name').textContent")) == "alpha.md")
    check("reopen not counted", app.repo.db.get("alpha.md")["opened"] == opens)
    check("failed build reported", "previous build" in (yield from js("$t.q('#status').textContent")))
    yield from js("$t.key('i', {}, $t.cm()); 1")
    yield 200
    yield from js("$t.type('^')")
    yield 1500
    check("cursor restored", text("alpha.md").split("\n\n", 1)[1][9] == "^", text("alpha.md"))

    (ROOT / "long.md").write_text("# Long\n\n" + "".join(
        f"## Part {i}\n\n" + "some words here\n\n" * 4 for i in range(30)))
    app.send("open", {"ref": "long.md"})
    yield 1500
    yield from js("for (const [p, k] of [['editor', '2'], ['preview', '3']]) if ($t.q('#'+p).classList.contains('collapsed')) $t.key(k, {ctrlKey: true}, document.body); 1")
    check("both text panes open", (yield from js("$t.q('#body .cm-scroller').clientHeight > 0 && $t.q('#render').clientHeight > 0")) == "true")
    # first line number in view in the editor, and the last heading above the preview's top
    top = ("(() => { const t = s => $t.q(s).getBoundingClientRect().top;"
           "const first = (sel, s) => [...document.querySelectorAll(sel)].filter(n => /Part \\d/.test(n.textContent)"
           " && n.getBoundingClientRect().top >= t(s) - 4)[0]?.textContent.match(/\\d+/)[0];"
           "return first('#body .cm-line', '#body .cm-scroller') + ',' + first('#render h2', '#render'); })()")
    for name, pane in (("editor", "#body .cm-scroller"), ("preview", "#render")):
        yield 500
        yield from js(f"$t.q('{pane}').scrollTop = $t.q('{pane}').scrollHeight / {2 if name == 'editor' else 4}; 1")
        yield 800
        a, b = (yield from js(top)).split(",")
        check(f"scrolling the {name} moves the other", a.isdigit() and b.isdigit() and int(a) > 3
              and abs(int(a) - int(b)) <= 1, f"{a},{b}")

    pick = lambda name, value: js(f"$t.q('[name={name}][value={value}]').click(); 1")
    yield from pick("defeditor", "standard")
    yield from js("$t.cm().focus(); $t.type('zq'); 1")
    yield 1500
    check("standard editor types at once", "zq" in text("long.md") and app.ui["defaultVim"] is False)
    check("no vim cursor in standard", (yield from js("!document.querySelector('#body .cm-fat-cursor')")) == "true")
    yield from pick("defeditor", "vim")
    yield 500
    check("vim comes back", (yield from js("!!document.querySelector('#body .cm-vimMode, #body .cm-fat-cursor, #body .cm-vimCursorLayer')")) == "true")
    yield from pick("defai", "off")
    yield 500
    check("defaults stored", app.ui["ai"] is False and not app.pipeline.enabled())
    yield from js("$t.q('#vim').click()")
    yield 500
    check("vim button toggles", (yield from js("$t.q('#vim').textContent")) == "Vim: off" and app.ui["vim"] is False
          and app.ui["defaultVim"] is True)


class Harness(App):
    def do_startup(self):
        App.do_startup(self)
        steps = script(self)

        def step():
            try:
                GLib.timeout_add(next(steps), step)
            except StopIteration:
                self.quit()
            except Exception as e:
                import traceback
                traceback.print_exc()
                failures.append(str(e))
                self.quit()
            return False
        GLib.timeout_add(100, step)


Harness().run([sys.argv[0]])
print(f"{len(failures)} failures")
sys.exit(bool(failures))
