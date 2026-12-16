import { EditorView, keymap, drawSelection, highlightActiveLine } from "@codemirror/view";
import { EditorState, Prec, Compartment } from "@codemirror/state";
import { history, defaultKeymap, historyKeymap, indentLess, indentMore } from "@codemirror/commands";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { languages } from "@codemirror/language-data";
import { syntaxHighlighting, HighlightStyle, indentUnit } from "@codemirror/language";
import { tags as t, classHighlighter } from "@lezer/highlight";
import { vim, Vim, getCM } from "@replit/codemirror-vim";
import MarkdownIt from "markdown-it";

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids);
  return n;
};

async function api(method, ...args) {
  const out = JSON.parse(await window.webkit.messageHandlers.api.postMessage(JSON.stringify({ method, args })));
  if ("error" in out) throw new Error(out.error);
  return out.ok;
}

let statusTimer;
function status(msg) {
  $("#status").textContent = msg;
  clearTimeout(statusTimer);
  statusTimer = setTimeout(() => ($("#status").textContent = ""), 12000);
}

// Note operations run one at a time, so a save can never land on the wrong note.
let chain = Promise.resolve();
const run = (fn) => (chain = chain.then(fn).catch((e) => { status(e.message); return false; }));

// ---------- state
let ui = { panes: { list: true, editor: true, preview: true }, query: "", showRelated: true, defaultSort: "date", ai: true, vim: true, defaultVim: true, only: [], hide: [] };
let sort = "date";
let note = null; // {rel, sep, crlf, baseBody, baseRelated, changed, external}
let rows = [], selected = null, saveTimer, loading = false;
const expanded = new Set();
const saveUi = () => api("ui", ui);

// ---------- title, tags, body
// On disk: "# Title", a blank line, the body. Tags are kept in the app's database, not in the file.
// A tag line already in a file is read as tags, and dropped the next time that note is changed.
const TAG_LINE = /^\s*(?:#(?=[\p{L}\p{N}_\/-]*\p{L})[\p{L}\p{N}_\/-]+(?:[\s,]+|$))+$/u;
function split(text, isMd) {
  let pos = 0, end = 0, title = null;
  const tags = [];
  for (const line of isMd ? text.match(/[^\n]*\n|[^\n]+$/g) ?? [] : []) {
    const bare = line.replace(/\n$/, ""), heading = /^\uFEFF?#[ \t]+(.*)/.exec(bare);
    pos += line.length;
    if (!bare.trim()) { if (end) end = pos; continue; }
    if (TAG_LINE.test(bare)) tags.push(...bare.match(/#[\p{L}\p{N}_\/-]+/gu).map((t) => t.slice(1)));
    else if (title === null && heading) title = heading[1].trim();
    else break;
    end = pos;
  }
  return { head: text.slice(0, end), title: title ?? "", tags: [...new Set(tags)], rest: text.slice(end) };
}
const parseTags = (s) => [...new Set(s.split(",")
  .map((t) => t.trim().replace(/^#+/, "").replace(/\s+/g, "-").replace(/[^\p{L}\p{N}_\/-]/gu, ""))
  .filter((t) => /\p{L}/u.test(t)))];

const fieldTags = () => parseTags($("#taglist").value);
const tagsChanged = () => String(fieldTags()) !== String(parseTags(note.tags.join(",")));
const stripTags = (head) => (head.match(/[^\n]*\n|[^\n]+$/g) ?? []).filter((l) => !TAG_LINE.test(l.replace(/\n$/, "")))
  .join("").replace(/^(\s*\n)+/, "");

// The whole note body as it should be on disk. An untouched note keeps its original bytes.
function compose() {
  const rest = main.state.doc.toString();
  if (!note) return rest;
  const title = $("#title").value.trim(), was = note.parts;
  if (title === was.title && rest === was.rest && !tagsChanged()) return was.head + rest;
  if (title !== was.title) return title ? "# " + title + "\n" + (rest ? "\n" + rest : "") : rest;
  let head = stripTags(was.head);
  if (head && rest && !was.rest) head = head.replace(/\n*$/, "\n\n");
  return head + rest;
}

// Show a body from disk in the title field and editor.
function setBody(text, fresh = false) {
  note.parts = split(text, !note.rel.endsWith(".txt"));
  $("#title").value = note.parts.title;
  (fresh ? setDoc : replaceDoc)(main, note.parts.rest);
}
function setTags(tags) {
  note.tags = tags;
  $("#taglist").value = tags.join(", ");
}

function toBody() {
  main.focus();
  const cm = getCM(main);
  if (cm && !main.state.doc.length && !cm.state.vim?.insertMode) Vim.handleKey(cm, "i", "mapping");
}
function toTags() {
  if (!note || $("#fields").hidden) return;
  setPane("editor", true);
  $("#taglist").focus();
}
for (const [id, next, back] of [["title", () => $("#taglist").focus(), null], ["taglist", toBody, () => $("#title").focus()]]) {
  $("#" + id).oninput = (e) => edited(e?.data === " ");
  $("#" + id).onkeydown = (e) => {
    if (e.key === "Tab" || e.key === "Enter") { e.preventDefault(); run(save); (e.shiftKey ? back : next)?.(); }
    else if (e.key === "Escape") { e.preventDefault(); main.focus(); }
  };
}

// ---------- editors
const style = HighlightStyle.define([
  { tag: t.heading, class: "tok-heading" }, { tag: t.emphasis, class: "tok-em" }, { tag: t.strong, class: "tok-strong" },
  { tag: [t.link, t.url], class: "tok-link" }, { tag: [t.processingInstruction, t.comment, t.quote], class: "tok-dim" },
]);
const keys = new Compartment(); // vim or standard editing
const keyMode = () => (ui.vim ? vim() : []);
const typing = (v) => getCM(v)?.state.vim?.insertMode ?? true; // standard mode is always typing
function makeState(doc) {
  return EditorState.create({ doc, extensions: [
    Prec.highest(keymap.of([
      { key: "Tab", run: (v) => {
          if (!typing(v)) return true;
          if (v.state.selection.main.empty) v.dispatch(v.state.replaceSelection("\t"), { scrollIntoView: true });
          else indentMore(v);
          return true;
        },
        shift: (v) => { if (typing(v)) indentLess(v); return true; } },
    ])),
    keys.of(keyMode()), history(), drawSelection(), highlightActiveLine(), EditorView.lineWrapping,
    indentUnit.of("\t"), EditorState.tabSize.of(4),
    markdown({ base: markdownLanguage, codeLanguages: languages }),
    syntaxHighlighting(style), syntaxHighlighting(classHighlighter),
    keymap.of([...defaultKeymap, ...historyKeymap]),
    EditorView.updateListener.of((u) => {
      if (!u.docChanged || loading) return;
      let word = false; // a space or newline was typed: save at once
      u.changes.iterChanges((_a, _b, _c, _d, added) => { word ||= /[ \n]/.test(added.toString()); });
      edited(word);
    }),
  ] });
}
const main = new EditorView({ state: makeState(""), parent: $("#body") });
const rel = new EditorView({ state: makeState(""), parent: $("#related") });
const relatedText = () => rel.state.doc.toString();
const setDoc = (view, text) => { loading = true; view.setState(makeState(text)); loading = false; };
function replaceDoc(view, text) {
  if (view.state.doc.toString() === text) return;
  const head = Math.min(view.state.selection.main.head, text.length);
  loading = true;
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text }, selection: { anchor: head } });
  loading = false;
}

function edited(now = false) {
  if (!note) return;
  $("#saved").textContent = "unsaved";
  syncRow();
  clearTimeout(saveTimer);
  if (now) run(save);
  else saveTimer = setTimeout(() => run(save), 1000);
  render();
}

const dirty = () => note && (compose() !== note.baseBody || relatedText() !== note.baseRelated || tagsChanged());

async function save() {
  clearTimeout(saveTimer);
  if (!note) return true;
  if (dirty()) {
    const body = compose(), related = relatedText(), tags = fieldTags();
    const title = $("#title").value.trim(), rest = main.state.doc.toString();
    let out;
    try {
      // tags first, so a tag line dropped from the file is already stored
      await api("set_tags", note.rel, tags);
      out = await api("save", note.rel, body, note.sep, related, note.baseBody, note.baseRelated, note.crlf);
    } catch (e) { $("#saved").textContent = "NOT SAVED"; throw e; }
    note.sep = out.sep;
    note.changed ||= out.written;
    note.baseBody = out.body;
    note.baseRelated = out.related;
    note.tags = tags;
    note.parts = { head: body.slice(0, body.length - rest.length), title, rest };
    // Take what the save returned, unless more was typed while it ran.
    if (compose() === body && out.body !== body) setBody(out.body);
    if (relatedText() === related) replaceDoc(rel, out.related);
    drawer();
  }
  $("#saved").textContent = "saved";
  return true;
}

// The timer in edited() restarts on every key, so this saves during non-stop typing.
setInterval(() => { if (dirty()) run(save); }, 10000);

// Pick up changes the linker made to the open note.
async function reload() {
  if (!note) return;
  const d = await api("read", note.rel);
  if (!d) return;
  const trim = (s) => s.replace(/\n+$/, "");
  if (!tagsChanged()) setTags(d.tags);
  if (compose() === note.baseBody && trim(d.body) !== trim(note.baseBody)) { setBody(d.body); note.baseBody = d.body; }
  note.sep = d.sep;
  if (relatedText() === note.baseRelated) { replaceDoc(rel, d.related); note.baseRelated = d.related; }
  drawer(); render();
}

async function closeNote() {
  if (!note) return;
  await save(); // throws, and keeps the note open, if the file can't be written
  await api("close", note.rel, !!note.changed);
  clearEditor();
  await refresh();
}

function clearEditor() {
  note = null;
  setDoc(main, ""); setDoc(rel, "");
  $("#name").textContent = "No note open";
  $("#saved").textContent = "";
  $("#linking").hidden = $("#drawer").hidden = $("#fields").hidden = true;
  render();
}

async function openNote(ref, { focus = true, restore = null } = {}) {
  if (note?.rel !== ref) {
    await closeNote();
    const d = await api("open", ref, !restore);
    note = { rel: ref, sep: d.sep, crlf: d.crlf, baseBody: d.body, baseRelated: d.related, external: d.external };
    setTags(d.tags); setBody(d.body, true); setDoc(rel, d.related);
    $("#fields").hidden = ref.endsWith(".txt");
    $("#name").textContent = ref;
    $("#name").title = d.path;
    $("#saved").textContent = "saved";
    $("#linking").hidden = d.external;
    $("#link-off").checked = d.linkOff;
    $("#related").hidden = true;
    drawer(); render();
    selected = ref;
    await refresh();
  }
  if (focus || restore) { setPane("editor", true); main.focus(); }
  if (restore) {
    main.dispatch({ selection: { anchor: Math.min(restore.cursor, main.state.doc.length) } });
    requestAnimationFrame(() => (main.scrollDOM.scrollTop = restore.scroll));
  }
}

function drawer() {
  const lines = relatedText().split("\n").slice(1).filter((l) => l.trim());
  const n = lines.reduce((sum, l) => sum + Math.max(1, (l.match(/\[\[/g) || []).length), 0);
  $("#drawer").hidden = !note || !relatedText();
  $("#related-toggle").textContent = `${$("#related").hidden ? "▴" : "▾"} Claude's links · ${n} link${n === 1 ? "" : "s"}`;
}
$("#related-toggle").onclick = () => {
  $("#related").hidden = !$("#related").hidden;
  drawer();
  if (!$("#related").hidden) { rel.requestMeasure(); rel.focus(); }
};

// ---------- preview
function wikilinks(md) {
  md.inline.ruler.before("link", "wikilink", (state, silent) => {
    const m = /^!?\[\[([^\[\]\n|]+)(?:\|([^\[\]\n]*))?\]\]/.exec(state.src.slice(state.pos));
    if (!m) return false;
    if (!silent) {
      state.push("link_open", "a", 1).attrs = [["href", "wiki:" + encodeURIComponent(m[1])]];
      state.push("text", "", 0).content = m[2] || m[1];
      state.push("link_close", "a", -1);
    }
    state.pos += m[0].length;
    return true;
  });
}
const plain = new MarkdownIt({ linkify: true }).use(wikilinks);
plain.core.ruler.push("source-lines", (state) => { // where each block came from, for scroll sync
  for (const t of state.tokens) if (t.map && t.nesting >= 0) t.attrSet("data-line", t.map[0] + (state.env.first ?? 0));
});
plain.validateLink = (url) => !/^\s*(javascript|vbscript|data):/i.test(url) || /^data:image\//i.test(url);
const image = plain.renderer.rules.image;
plain.renderer.rules.image = (tokens, i, options, env, self) => {
  const src = tokens[i].attrGet("src");
  if (!/^[a-z]+:/i.test(src)) tokens[i].attrSet("src", "notesfile://" + new URL(src, "file://" + env.dir).pathname);
  return image(tokens, i, options, env, self);
};
function render() {
  const out = $("#render");
  if (!note) { out.replaceChildren(); return; }
  const env = { dir: encodeURI($("#name").title.replace(/[^/]*$/, "")) };
  const text = compose();
  if (note.rel.endsWith(".txt")) out.replaceChildren(el("pre", { textContent: text }));
  else {
    const p = split(text, true), head = stripTags(p.head);
    env.first = 1 - head.split("\n").length; // number lines as the editor does; the title is above line 0
    out.innerHTML = plain.render(head + p.rest, env); // raw HTML is off
    delete env.first;
  }
  if (ui.showRelated && relatedText()) {
    const block = el("div", { className: "related-block" });
    block.innerHTML = plain.render(relatedText(), { dir: env.dir });
    block.querySelectorAll("[data-line]").forEach((n) => n.removeAttribute("data-line"));
    out.append(block);
  }
  if (main.hasFocus) follow(main.scrollDOM);
}

// ---------- scroll sync: the top source line of one pane is kept at the top of the other
let driver = null, driverUntil = 0; // the pane being scrolled; the other one's echo is ignored
function anchors() { // [editor line (from 0, fractions allowed), preview offset]
  const out = $("#render"), base = out.getBoundingClientRect().top - out.scrollTop;
  const list = [[0, 0]];
  for (const n of out.querySelectorAll("[data-line]")) {
    const line = +n.dataset.line, top = n.getBoundingClientRect().top - base, last = list[list.length - 1];
    if (line > last[0] && top > last[1]) list.push([line, top]);
  }
  const end = [main.state.doc.lines, out.scrollHeight];
  while (list.length > 1 && list[list.length - 1][0] >= end[0]) list.pop();
  list.push(end);
  return list;
}
function between(list, value, from, to) {
  let i = 1;
  while (i < list.length - 1 && list[i][from] < value) i++;
  const a = list[i - 1], b = list[i];
  return a[to] + (b[to] - a[to]) * Math.min(1, Math.max(0, (value - a[from]) / (b[from] - a[from] || 1)));
}
function follow(source) {
  const editor = main.scrollDOM, out = $("#render");
  const target = source === editor ? out : editor;
  const max = source.scrollHeight - source.clientHeight, room = target.scrollHeight - target.clientHeight;
  if (!note || !source.clientHeight || !target.clientHeight || max <= 0) return;
  if (driver && driver !== source && performance.now() < driverUntil) return;
  driver = source; driverUntil = performance.now() + 200;
  const pad = main.documentPadding.top;
  let to;
  if (source.scrollTop <= 1) to = 0;
  else if (source.scrollTop >= max - 1) to = room;
  else if (source === editor) {
    const h = Math.max(0, editor.scrollTop - pad), block = main.lineBlockAtHeight(h);
    const line = main.state.doc.lineAt(block.from).number - 1 + Math.min(1, (h - block.top) / block.height);
    to = between(anchors(), line, 0, 1);
  } else {
    const line = between(anchors(), out.scrollTop, 1, 0), whole = Math.min(Math.floor(line), main.state.doc.lines - 1);
    const block = main.lineBlockAt(main.state.doc.line(whole + 1).from);
    to = pad + block.top + block.height * Math.min(1, line - whole);
  }
  target.scrollTop = to;
}
for (const pane of [main.scrollDOM, $("#render")]) pane.addEventListener("scroll", () => follow(pane), { passive: true });
$("#render").addEventListener("click", (e) => {
  const a = e.target.closest("a");
  if (!a) return;
  e.preventDefault();
  run(async () => {
    const ref = await api("follow", a.getAttribute("href"), note.rel);
    if (ref) await openNote(ref);
  });
});

// ---------- panes
function applyPanes() {
  for (const [name, open] of Object.entries(ui.panes)) {
    $("#" + name).classList.toggle("collapsed", !open);
    $(`[data-rail=${name}]`).classList.toggle("shown", !open);
    $(`[data-pane=${name}]`).checked = open;
  }
  // With the text panes shut, let the list take the room.
  $("#list").style.flex = !ui.panes.editor && !ui.panes.preview ? "1" : "";
}
function setPane(name, open) {
  if (ui.panes[name] === open) return;
  if (!open && Object.values(ui.panes).filter(Boolean).length === 1) { $(`[data-pane=${name}]`).checked = true; return; }
  ui.panes[name] = open;
  applyPanes(); saveUi();
  if (!open && $("#" + name).contains(document.activeElement)) document.activeElement.blur();
}
$$("[data-rail]").forEach((b) => (b.onclick = () => setPane(b.dataset.rail, true)));
$$("[data-collapse]").forEach((n) => n.addEventListener("click", (e) => {
  if (n.tagName === "HEADER" && e.target.closest("button, label, input")) return;
  setPane(n.dataset.collapse, false);
}));
$$("[data-pane]").forEach((c) => (c.onchange = () => setPane(c.dataset.pane, c.checked)));

// ---------- list
async function refresh() {
  rows = await api("list", ui.query, sort, ui.only, ui.hide);
  const n = ui.only.length + ui.hide.length;
  $("#tags").textContent = `Filter index by tags${n ? ` (${n})` : ""} ▾`;
  $("#tags").classList.toggle("active", n > 0);
  if (!rows.some((r) => r.rel === selected)) selected = rows[0]?.rel ?? null;
  drawList();
}
function drawList() {
  const top = $("#notes").scrollTop;
  const names = { title: "In the title", tags: "In the tags", body: "In the body" };
  $("#notes").replaceChildren(...rows.flatMap((r, i) => r.group && r.group !== rows[i - 1]?.group
    ? [el("li", { className: "group", textContent: names[r.group] }), item(r)] : [item(r)]));
  $("#notes").scrollTop = top;
}
function select(ref, scroll = false) {
  selected = ref;
  $$("#notes > li").forEach((li) => {
    li.classList.toggle("sel", li.dataset.rel === ref);
    if (scroll && li.dataset.rel === ref) li.scrollIntoView({ block: "nearest" });
  });
}
function button(text, fn, props = {}) {
  return el("button", { textContent: text, ...props, onclick: (e) => { e.stopPropagation(); fn(); } });
}
// Delete asks inside its own button: the first click arms it, the second deletes.
let armed = null, armTimer; // kept outside the button so a list redraw does not disarm it
function disarm() {
  armed = null;
  clearTimeout(armTimer);
  $$("#notes .delete").forEach((b) => { b.textContent = "Delete"; b.classList.remove("armed"); });
}
function deleteButton(ref) {
  const b = button(armed === ref ? "Confirm deletion?" : "Delete", () => {
    if (armed === ref) { disarm(); run(() => remove(ref, true)); return; }
    disarm();
    armed = ref;
    b.textContent = "Confirm deletion?";
    b.classList.add("armed");
    armTimer = setTimeout(disarm, 5000);
  }, { className: armed === ref ? "delete armed" : "delete", title: "Click twice (or press Del)" });
  b.onmouseleave = () => { if (armed === ref && b.isConnected) disarm(); };
  return b;
}
// The open note's row follows the title and tags fields as they are typed.
function shown(r) {
  if (note?.rel !== r.rel || r.rel.endsWith(".txt")) return r;
  const stem = r.rel.split("/").pop().replace(/\.[^.]+$/, "");
  return { title: $("#title").value.trim() || stem, tags: fieldTags().map((t) => t.toLowerCase()) };
}
const tagText = (tags) => tags.map((t) => "#" + t).join(" ");
function syncRow() {
  const li = $$("#notes > li").find((n) => n.dataset.rel === note.rel), r = rows.find((n) => n.rel === note.rel);
  if (!li || !r) return;
  const now = shown(r);
  li.querySelector(".title").textContent = now.title;
  li.querySelector(".tags").textContent = tagText(now.tags);
}
function item(r) {
  const li = el("li", { onclick: () => { select(r.rel); run(() => openNote(r.rel)); } });
  li.dataset.rel = r.rel;
  li.classList.toggle("sel", r.rel === selected);
  li.classList.toggle("current", r.rel === note?.rel);
  const now = shown(r);
  li.append(
    el("div", { className: "row" }, el("span", { className: "title", textContent: now.title, title: r.rel }),
      button(`${expanded.has(r.rel) ? "▾" : "▸"} Show related notes`, () => { expanded.has(r.rel) ? expanded.delete(r.rel) : expanded.add(r.rel); drawList(); }, { className: "expand" })),
    el("div", { className: "meta tags", textContent: tagText(now.tags) }),
    el("div", { className: "meta", textContent: `${r.kind !== "Note" ? r.kind + " · " : ""}opened ${r.opened} / edited ${r.edited}${r.hits ? ` · ${r.hits} hits` : ""}` }),
    el("div", { className: "actions" },
      button("Copy path", () => run(async () => { await api("copy_path", r.rel); status("Path copied"); })),
      button("Show", () => run(() => api("reveal", r.rel)), { title: "Show in files" }),
      button("Rename", () => run(() => rename(r.rel)), { title: "F2" }),
      deleteButton(r.rel)),
  );
  if (expanded.has(r.rel)) {
    const ul = el("ul", { className: "assoc" });
    li.append(ul);
    api("associated", r.rel).then((links) => {
      ul.replaceChildren(...links.map((l) => el("li", {
        textContent: `${{ out: "→", in: "←", both: "↔" }[l.dir]} ${l.title}`, title: l.rel,
        onclick: (e) => { e.stopPropagation(); run(() => openNote(l.rel)); },
      })));
      if (!links.length) ul.append(el("li", { className: "none", textContent: "No associated notes" }));
    });
  }
  return li;
}

function ask({ text, input = null, check = null, ok }) {
  const d = $("#dialog");
  $("#dlg-text").textContent = text;
  $("#dlg-input").hidden = input === null;
  $("#dlg-input").value = input ?? "";
  $("#dlg-check-row").hidden = check === null;
  $("#dlg-check-row span").textContent = check ?? "";
  $("#dlg-check").checked = true;
  $("#dlg-ok").textContent = ok;
  d.returnValue = "";
  d.showModal();
  if (input !== null) $("#dlg-input").select(); else $("#dlg-ok").focus();
  return new Promise((resolve) => (d.onclose = () =>
    resolve(d.returnValue === "ok" ? { input: $("#dlg-input").value, check: $("#dlg-check").checked } : null)));
}
// Enter in the text box means OK, not the first button (Cancel).
$("#dlg-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("#dialog").close("ok"); } };

function guardCapture(ref) {
  if (note?.rel === ref && rows.find((r) => r.rel === ref)?.unnamed) throw new Error("Close this new capture first; it has no name yet");
}
async function rename(ref) {
  guardCapture(ref);
  const file = ref.split("/").pop(), stem = file.replace(/\.[^.]+$/, "");
  const others = await api("linking_notes", ref);
  const answer = await ask({ text: `Rename ${file}`, input: stem, ok: "Rename",
    check: others ? `Update links to it in ${others} other note${others === 1 ? "" : "s"}` : null });
  if (!answer) return;
  if (note) await save();
  const next = await api("rename", ref, answer.input, answer.check);
  renamed(ref, next);
  await reload(); // its own links, or links in the open note, may have changed
  await refresh();
}
function renamed(old, next) {
  if (note?.rel === old) {
    note.rel = next;
    $("#name").textContent = next;
    $("#name").title = $("#name").title.slice(0, -old.length) + next;
  }
  if (selected === old) selected = next;
  if (expanded.delete(old)) expanded.add(next);
}
async function remove(ref, confirmed = false) {
  guardCapture(ref);
  if (!confirmed && !(await ask({ text: `Move ${ref} to the trash?`, ok: "Delete" }))) return;
  if (note?.rel === ref) {
    await save();
    clearEditor();
  }
  await api("delete", ref);
  await refresh();
}

function toList() {
  setPane("list", true);
  $("#search").focus();
  $("#search").select();
}
function syncSearch() {
  $("#search").value = ui.query;
  $$("[data-sort]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.sort === sort));
}
$$("[data-sort]").forEach((b) => (b.onclick = () => { sort = b.dataset.sort; syncSearch(); run(refresh); }));
$("#search").oninput = () => { ui.query = $("#search").value; saveUi(); run(refresh); };
$("#clear").onclick = () => { ui.query = ""; syncSearch(); saveUi(); run(refresh); $("#search").focus(); };

function move(step) {
  const i = rows.findIndex((r) => r.rel === selected);
  const next = rows[Math.max(0, Math.min(rows.length - 1, i + step))];
  if (next) select(next.rel, true);
}
$("#search").onkeydown = (e) => {
  if (e.key === "Enter" && selected) { e.preventDefault(); run(() => openNote(selected)); }
  else if (e.key === "ArrowDown") { e.preventDefault(); $("#notes").focus(); }
  else if (e.key === "Escape") { e.preventDefault(); setPane("editor", true); main.focus(); }
};
$("#notes").onkeydown = (e) => {
  const actions = {
    j: () => move(1), ArrowDown: () => move(1), k: () => move(-1), ArrowUp: () => move(-1),
    Enter: () => selected && run(() => openNote(selected)),
    F2: () => selected && run(() => rename(selected)),
    Delete: () => selected && run(() => remove(selected)),
    Escape: () => { setPane("editor", true); main.focus(); },
  };
  if (actions[e.key] && !e.ctrlKey && !e.altKey) { e.preventDefault(); actions[e.key](); }
};

// ---------- tag filter
async function drawTags() {
  const counts = await api("tags");
  // keep a selected tag listed even if no note has it any more, so it can be cleared
  const names = [...new Set([...Object.keys(counts), ...ui.only, ...ui.hide])].sort();
  const apply = () => { saveUi(); run(async () => { await refresh(); await drawTags(); }); };
  const toggle = (list, other, tag) => {
    ui[list] = ui[list].includes(tag) ? ui[list].filter((t) => t !== tag) : [...ui[list], tag];
    ui[other] = ui[other].filter((t) => t !== tag);
    apply();
  };
  const items = names.map((tag) => {
    const only = button("Only", () => toggle("only", "hide", tag), { className: "only" });
    const hide = button("Hide", () => toggle("hide", "only", tag), { className: "hide" });
    only.setAttribute("aria-pressed", ui.only.includes(tag));
    hide.setAttribute("aria-pressed", ui.hide.includes(tag));
    const row = el("div", {}, el("span", { textContent: `#${tag} (${counts[tag] || 0})` }), only, hide);
    row.dataset.tag = tag;
    return row;
  });
  if (ui.only.length || ui.hide.length)
    items.push(el("div", {}, button("Clear all", () => { ui.only = []; ui.hide = []; apply(); })));
  if (!names.length) items.push(el("div", { className: "none", textContent: "No tags yet. Add them in a note's Tags field." }));
  $("#tag-menu").replaceChildren(...items);
}
$("#tags").onclick = () => run(async () => {
  if (!$("#tag-menu").hidden) { $("#tag-menu").hidden = true; return; }
  await save(); // so tags just typed are listed
  await drawTags();
  $("#tag-menu").hidden = false;
});
$("#tags-clear").onclick = () => run(async () => {
  ui.only = []; ui.hide = []; saveUi();
  await refresh();
  if (!$("#tag-menu").hidden) await drawTags();
});
// composedPath, because a clicked row is redrawn before the event gets here
document.addEventListener("mousedown", (e) => { if (!e.composedPath().some((n) => n.id === "tag-menu" || n.id === "tags" || n.id === "tags-clear")) $("#tag-menu").hidden = true; });

// ---------- toolbar, menus, keys
$$("[name=defsort]").forEach((r) => (r.onchange = () => { ui.defaultSort = r.value; saveUi(); }));
function setVim(on) {
  ui.vim = on;
  for (const view of [main, rel]) view.dispatch({ effects: keys.reconfigure(keyMode()) });
  $("#vim").textContent = `Vim: ${on ? "on" : "off"}`;
  $("#vim").setAttribute("aria-pressed", on);
}
$("#vim").onclick = () => { setVim(!ui.vim); saveUi(); main.focus(); };
$$("[name=defai]").forEach((r) => (r.onchange = () => { ui.ai = r.value === "on"; saveUi(); }));
$$("[name=defeditor]").forEach((r) => (r.onchange = () => { ui.defaultVim = r.value === "vim"; setVim(ui.defaultVim); saveUi(); }));
$("#link-off").onchange = (e) => run(async () => { if (note) await api("link_off", note.rel, e.target.checked); });
$$(".menu > button").forEach((b) => (b.onclick = () => {
  const was = b.parentElement.classList.contains("open");
  $$(".menu").forEach((m) => m.classList.remove("open"));
  b.parentElement.classList.toggle("open", !was);
}));
document.addEventListener("mousedown", (e) => { if (!e.target.closest(".menu")) $$(".menu").forEach((m) => m.classList.remove("open")); });

const restart = () => run(async () => {
  await save(); // no linking on restart
  status("Restarting…");
  await api("restart", { ref: note?.rel ?? null, cursor: main.state.selection.main.head, scroll: main.scrollDOM.scrollTop });
});
$("#restart").onclick = restart;

// openNote saves and closes the current note first.
const newNote = () => run(async () => {
  await openNote(await api("capture"));
  $("#title").focus();
});

$("#new").onclick = newNote;

window.addEventListener("keydown", (e) => {
  if (!e.ctrlKey || e.altKey || e.metaKey || $("#dialog").open) return;
  const key = e.key.toLowerCase();
  const pane = { 1: "list", b: "list", 2: "editor", 3: "preview" }[key];
  const action = pane ? () => setPane(pane, !ui.panes[pane])
    : { n: newNote, p: toList, f: toList, t: toTags, s: () => run(save) }[key];
  if (!action || e.shiftKey) return;
  e.preventDefault(); e.stopPropagation();
  action();
}, true);

Vim.map("jk", "<Esc>", "insert");
const close = () => run(async () => { await closeNote(); toList(); });
Vim.defineEx("write", "w", () => run(save));
Vim.defineEx("quit", "q", close);
Vim.defineEx("wq", "wq", close);
Vim.defineEx("xit", "x", close);
Vim.defineEx("edit", "e", () => setTimeout(toList));

// ---------- events from the app
window.notesapp = {
  event(name, data) {
    if (name === "status") status(data);
    else if (name === "open") run(() => openNote(data.ref, { restore: data.restore }));
    else if (name === "restart") restart();
    else if (name === "capture") newNote();
    else if (name === "related") run(async () => { if (note?.rel === data.rel) await reload(); await refresh(); });
    else if (name === "renamed") run(async () => { renamed(data.old, data.new); await reload(); await refresh(); });
    else if (name === "flush") run(async () => { await closeNote(); await api("done", data.then); });
  },
};
// Files may change outside the app.
window.addEventListener("focus", () => run(async () => { await reload(); await refresh(); }));

run(async () => {
  const init = await api("init");
  ui = { ...ui, ...init.ui, panes: { ...ui.panes, ...init.ui.panes } };
  sort = ui.defaultSort;
  applyPanes(); syncSearch(); setVim(ui.defaultVim); render();
  $(`[name=defai][value=${ui.ai ? "on" : "off"}]`).checked = true;
  $(`[name=defeditor][value=${ui.defaultVim ? "vim" : "standard"}]`).checked = true;
  $("#opt-related").checked = ui.showRelated;
  $(`[name=defsort][value=${ui.defaultSort}]`).checked = true;
  await refresh();
});
