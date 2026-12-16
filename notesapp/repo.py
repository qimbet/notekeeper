"""The notes folder and every operation on it. No GUI, no Claude."""
import hashlib
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import text as T
from .db import DB

SKIP = {".git", ".obsidian", ".notes-app", "node_modules"}
EXTS = {".md", ".txt"}
MAX_BYTES = 5_000_000


class NoteError(Exception):
    pass


def read(path):
    """Text with line endings untouched."""
    if os.path.getsize(path) > MAX_BYTES:
        raise NoteError("File is too large")
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except UnicodeDecodeError:
        raise NoteError("Not a UTF-8 text file")


def write(path, content):
    path = Path(os.path.realpath(path))  # keep symlinks as symlinks
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    if path.exists():
        os.chmod(tmp, path.stat().st_mode & 0o7777)
    os.replace(tmp, path)


def digest(content):
    """Fingerprint of the note's own text, ignoring the Related section."""
    return hashlib.sha256(T.body_of(content.replace("\r\n", "\n")).rstrip("\n").encode()).hexdigest()


def from_claude(path):
    """Files in Claude's workspace or temp folders."""
    p = os.path.realpath(path)
    workspace = os.path.realpath(os.path.expanduser("~/claude-workspace"))
    return p.startswith((workspace + os.sep, "/tmp/claude-"))


class Repo:
    def __init__(self, root, data, trash=None):
        self.root = Path(root)
        self.data = Path(data)
        if not self.root.exists():
            self.root.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(self.root)], check=False)
        self.db = DB(self.data / "notes.db")
        self.lock = threading.RLock()  # guards read-modify-write of note files
        self.trash = trash

    # --- identity
    def rel(self, path):
        """RelPath for a file inside the root that counts as a note, else None."""
        try:
            r = Path(os.path.abspath(path)).relative_to(self.root)
        except ValueError:
            return None
        if r.suffix.lower() not in EXTS or SKIP & set(r.parts[:-1]):
            return None
        return r.as_posix()

    def path(self, rel):
        """Accepts a RelPath or an absolute path (file outside the root)."""
        return Path(rel) if os.path.isabs(rel) else self.root / rel

    def all(self):
        out = []
        for d, dirs, files in os.walk(self.root):
            dirs[:] = [x for x in dirs if x not in SKIP]
            out += [(Path(d) / f).relative_to(self.root).as_posix() for f in files
                    if Path(f).suffix.lower() in EXTS and not f.startswith(".")]
        return out

    def texts(self):
        out = {}
        for r in self.all():
            try:
                out[r] = read(self.root / r)
            except (NoteError, OSError):
                pass
        return out

    # --- listing
    def tags_for(self, rel, content):
        """Tags live in the database. A tag line found in a file (older notes, outside edits) counts too."""
        found = {t.lower(): t for t in self.db.tags(rel)}
        for t in T.tags_of(content) if not rel.lower().endswith(".txt") else ():
            found.setdefault(t.lower(), t)
        return list(found.values())

    def list(self, query="", sort="date", only=(), hide=()):
        """With a query, rows are grouped: title matches, then tag matches, then body matches."""
        words = [re.compile(re.escape(w), re.I) for w in query.split()]
        rows = []
        meta = {r["relpath"]: dict(r) for r in self.db.q("SELECT * FROM notes")}
        for rel, content in self.texts().items():
            tags = [t.lower() for t in self.tags_for(rel, content)]
            if not set(only) <= set(tags) or set(hide) & set(tags):
                continue
            title, group, hits = T.title_of(rel, content), "", 0
            if words:
                names, body = f"{title}\n{rel}", T.body_of(content)
                tagged = " ".join("#" + t for t in tags)
                if all(w.search(names) for w in words):
                    group = "title"
                elif all(w.search(tagged) for w in words):
                    group = "tags"
                elif all(w.search(f"{names}\n{tagged}\n{body}") for w in words):
                    group = "body"  # including words spread over title, tags and body
                    hits = sum(len(w.findall(body)) for w in words)
                else:
                    continue
            m = meta.get(rel, {})
            rows.append(dict(rel=rel, title=title, group=group, kind=T.kind_of(rel),
                             opened=m.get("opened", 0), edited=m.get("edited", 0),
                             unnamed=m.get("unnamed", 0), hits=hits, tags=tags,
                             mtime=(self.root / rel).stat().st_mtime))
        key = {"date": lambda r: (r["mtime"],),
               "opened": lambda r: (r["opened"], r["mtime"]),
               "edited": lambda r: (r["edited"], r["mtime"])}[sort]
        rows.sort(key=key, reverse=True)
        order = ["", "title", "tags", "body"]
        rows.sort(key=lambda r: (order.index(r["group"]), -r["hits"]))
        return rows

    def tags(self):
        """{tag: number of notes}"""
        counts = {}
        for rel, content in self.texts().items():
            for tag in {t.lower() for t in self.tags_for(rel, content)}:
                counts[tag] = counts.get(tag, 0) + 1
        return dict(sorted(counts.items()))

    def associated(self, rel):
        """Notes this one links to, and notes that link to it."""
        texts = self.texts()
        rels = list(texts)
        found = {}
        for target in T.wiki_targets(texts.get(rel, "")):
            r = T.resolve(target, rels, rel)
            if r and r != rel:
                found[r] = "out"
        for other, content in texts.items():
            if other != rel and any(T.resolve(t, rels, other) == rel for t in T.wiki_targets(content)):
                found[other] = "both" if other in found else "in"
        return [dict(rel=r, title=T.title_of(r, texts[r]), dir=d) for r, d in sorted(found.items())]

    # --- read / save
    def load(self, rel):
        p = self.path(rel)
        content = read(p)
        crlf = "\r\n" in content
        body, sep, related = T.split_related(content.replace("\r\n", "\n"))
        return dict(rel=rel, body=body, sep=sep, related=related, crlf=crlf, path=str(p),
                    title=T.title_of(p.name if os.path.isabs(rel) else rel, content))

    def save(self, rel, body, sep, related, base_body, base_related, crlf=False):
        """Three-way save: a part the user did not touch never overwrites a newer one on disk."""
        with self.lock:
            p = self.path(rel)
            conflict = None
            if p.exists():
                disk = read(p)
                dbody, dsep, drel = T.split_related(disk.replace("\r\n", "\n"))
                # trailing newlines move in and out of the body as Related appears, so ignore them
                d, b, mine = (x.rstrip("\n") for x in (dbody, base_body, body))
                if body == base_body and d != b:
                    body, sep = dbody, dsep
                elif d not in (b, mine):
                    conflict = self._backup(p, disk)
                if related == base_related and drel != base_related:
                    related, sep = drel, dsep or sep
                elif drel not in (base_related, related):
                    conflict = conflict or self._backup(p, disk)
            else:
                disk = None
                p.parent.mkdir(parents=True, exist_ok=True)
            if related and body != base_body:  # keep one blank line above Related
                sep = "\n" * max(0, 2 - (len(body) - len(body.rstrip("\n")))) if body else ""
            new = T.join_related(body, sep, related)
            if crlf:
                new = new.replace("\n", "\r\n")
            if new != disk:
                write(p, new)
            return dict(body=body, sep=sep, related=related, conflict=conflict, written=new != disk)

    def _backup(self, p, content):
        d = self.data / "conflicts"
        d.mkdir(exist_ok=True)
        out = d / f"{datetime.now():%Y%m%d_%H%M%S_%f}_{p.name}"
        write(out, content)
        return str(out)

    # --- create / rename / delete / import
    def capture(self):
        stem = f"{datetime.now():%Y-%m-%d_%H%M%S}"
        rel, n = f"{stem}.md", 1
        with self.lock:
            while (self.root / rel).exists():
                n += 1
                rel = f"{stem}-{n}.md"
            (self.root / rel).touch()
        self.db.set(rel, unnamed=1, deleted=0)
        self.db.set_tags(rel, [])  # nothing left over from an older file of this name
        return rel

    def discard_if_empty_capture(self, rel):
        p = self.root / rel
        if self.db.get(rel).get("unnamed") and p.exists() and not read(p).strip() and not self.db.tags(rel):
            p.unlink()
            self.db.q("DELETE FROM notes WHERE relpath=?", rel)
            self.db.q("DELETE FROM queue WHERE relpath=?", rel)
            return True
        return False

    def free_name(self, rel):
        stem, ext = os.path.splitext(rel)
        n, out = 1, rel
        while (self.root / out).exists():
            n += 1
            out = f"{stem} {n}{ext}"
        return out

    def new_rel_for(self, rel, new_name):
        name = T.safe_filename(new_name)
        ext = os.path.splitext(rel)[1]
        if name.lower().endswith(ext.lower()):
            name = name[:-len(ext)].rstrip(" .")
        if not name:
            raise NoteError("Empty name")
        d = os.path.dirname(rel)
        return f"{d}/{name}{ext}" if d else name + ext

    def linking_notes(self, rel):
        texts = self.texts()
        rels = list(texts)
        return [o for o, c in texts.items()
                if o != rel and any(T.resolve(t, rels, o) == rel for t in T.wiki_targets(c))]

    def rename(self, rel, new_name, update_links=True):
        with self.lock:
            new = self.new_rel_for(rel, new_name)
            if new == rel:
                return new
            src, dst = self.root / rel, self.root / new
            if dst.exists() and not os.path.samefile(src, dst):
                raise NoteError("A file with that name already exists")
            texts = self.texts()
            old_rels = list(texts)
            new_rels = [new if r == rel else r for r in old_rels]
            os.rename(src, dst)
            self.db.rename(rel, new)
            self.db.set(new, unnamed=0)
            for other, content in texts.items():
                target = new if other == rel else other
                changed = T.rewrite_links(content, other, rel, new, old_rels, new_rels) \
                    if update_links or other == rel else content
                if changed != content:
                    write(self.root / target, changed)
            return new

    def delete(self, rel):
        with self.lock:
            self.trash(str(self.root / rel))
            self.db.set(rel, deleted=1)
            self.db.q("DELETE FROM queue WHERE relpath=?", rel)
            self.db.q("DELETE FROM links WHERE src=?", rel)

    def import_file(self, source):
        """Copy a file from Claude into the notes folder and tag it #claude.

        Opening it again refreshes the copy, unless the copy was edited here: then it is
        left alone, and a newer source becomes a second copy."""
        source = os.path.realpath(source)
        if Path(source).suffix.lower() not in EXTS or not os.path.isfile(source):
            raise NoteError("Only .md and .txt files can be imported")
        inside = self.rel(source)
        if inside:
            return inside
        content = read(source)
        new = digest(content)
        with self.lock:
            rows = self.db.q("SELECT relpath FROM notes WHERE source_path=?", source)
            rel = next((r["relpath"] for r in rows if (self.root / r["relpath"]).exists()), None)
            if rel:
                disk = read(self.root / rel)
                mine, last = digest(disk), self.db.import_hash(rel)
                if new != mine and mine == last:  # untouched here: refresh
                    _, sep, related = T.split_related(disk)
                    if related:
                        content = T.join_related(T.body_of(content).rstrip("\n"), sep, related)
                    write(self.root / rel, content)
                elif new != mine and new != last:  # both changed: keep both
                    self.db.set(rel, source_path=None)
                    rel = None
            if not rel:
                rel = self.free_name(os.path.basename(source))
                write(self.root / rel, content)
                self.db.set_tags(rel, [])
            tags = self.db.tags(rel)
            if "claude" not in (t.lower() for t in tags):
                self.db.set_tags(rel, tags + ["claude"])
            self.db.set(rel, source_path=source, deleted=0)
            self.db.set_import_hash(rel, new)
        return rel

    def touched(self, rel):
        self.db.bump(rel, "opened")
        self.db.set(rel, last_opened=time.time(), deleted=0)
