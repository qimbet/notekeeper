"""Pure functions on note text: Related section, wikilinks, titles, hashes."""
import hashlib
import posixpath
import re

FENCE = re.compile(r"^\s*(```|~~~)")
WIKI = re.compile(r"\[\[([^\[\]\n|#]*)(#[^\[\]\n|]*)?(\|[^\[\]\n]*)?\]\]")
JIRA = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d{1,6})\b")
NOT_JIRA = {"UTF", "SHA", "ISO", "RFC", "CVE", "MD", "AES", "RSA", "HTTP", "TLS", "IPV", "X"}


def _outside_fences(text):
    """Yield (offset, line) for lines that are not inside a code fence."""
    pos, fence = 0, None
    for line in text.splitlines(keepends=True):
        m = FENCE.match(line)
        if fence:
            if m and m.group(1) == fence:
                fence = None
        elif m:
            fence = m.group(1)
        else:
            yield pos, line
        pos += len(line)


def split_related(text):
    """(body, sep, related) with body + sep + related == text.
    Related = the last '## Related' heading to EOF, if no later #/## heading."""
    start = None
    for pos, line in _outside_fences(text):
        if re.match(r"##[ \t]+Related[ \t]*$", line.rstrip("\r\n")):
            start = pos
        elif re.match(r"#{1,2}[ \t]", line):
            start = None
    if start is None:
        return text, "", ""
    head = text[:start]
    body = head.rstrip("\r\n")
    return body, head[len(body):], text[start:]


def join_related(body, sep, related):
    if not related:
        return body + sep
    if body and not sep:  # leave one blank line above the heading
        sep = "\n" * max(0, 2 - (len(body) - len(body.rstrip("\n"))))
    return body + sep + related


def body_of(text):
    return split_related(text)[0]


def content_hash(text):
    body = body_of(text).replace("\r\n", "\n").rstrip("\n")
    return hashlib.sha256(body.encode()).hexdigest()


def title_of(rel, text):
    name = posixpath.basename(rel)
    if name.lower().endswith(".md"):
        for _, line in _outside_fences(text):
            m = re.match(r"#[ \t]+(.+)", line.rstrip("\r\n"))
            if m:
                return m.group(1).strip()[:300]
    return posixpath.splitext(name)[0][:300]


# a tag needs at least one letter, so "#12" stays an issue number
TAG_LINE = re.compile(r"\s*(?:#(?=[\w/-]*[^\W\d_])[\w/-]+(?:[\s,]+|$))+")


def head_of(text):
    """(title, tags) from the lines at the top of a note: a '# Title' and lines of hashtags."""
    tags, title = [], None
    for line in text.lstrip("\ufeff").splitlines():
        if not line.strip():
            continue
        heading = re.match(r"#[ \t]+(.*)", line)
        if TAG_LINE.fullmatch(line):
            tags += [t.lower() for t in re.findall(r"#([\w/-]+)", line)]
        elif title is None and heading:
            title = heading.group(1).strip()
        else:
            break
    return title or "", list(dict.fromkeys(tags))


def tags_of(text):
    return head_of(text)[1]


def kind_of(rel):
    return {"meetings": "Meeting", "claude": "Claude"}.get(rel.split("/")[0], "Note") if "/" in rel else "Note"


def _noext(p):
    stem, ext = posixpath.splitext(p)
    return stem if ext.lower() in (".md", ".txt") else p


def resolve(target, all_rels, current=""):
    """Repo path (with/without extension), then bare file name, then relative to current note."""
    target = target.strip().lstrip("/")
    if not target:
        return current or None
    low = target.lower()
    ordered = sorted(all_rels, key=lambda r: (r.count("/"), not r.lower().endswith(".md"), r))
    for r in ordered:
        if low in (r.lower(), _noext(r).lower()):
            return r
    if "/" not in low:
        for r in ordered:
            name = posixpath.basename(r).lower()
            if low in (name, _noext(name)):
                return r
    rel = posixpath.normpath(posixpath.join(posixpath.dirname(current), target)).lower()
    for r in ordered:
        if rel in (r.lower(), _noext(r).lower()):
            return r
    return None


def link_name(rel, all_rels):
    """Shortest wikilink target that resolves back to rel."""
    for cand in (_noext(posixpath.basename(rel)), _noext(rel), rel):
        if resolve(cand, all_rels) == rel:
            return cand
    return rel


def wiki_targets(text):
    return [m.group(1) for _, line in _outside_fences(text) for m in WIKI.finditer(line) if m.group(1).strip()]


def rewrite_links(text, current, old, new, old_rels, new_rels):
    """Point every wikilink that resolved to `old` at `new`, keeping its form."""
    edits = []
    for pos, line in _outside_fences(text):
        code = [c.span() for c in re.finditer(r"`[^`\n]*`", line)]
        for m in WIKI.finditer(line):
            target = m.group(1)
            if not target.strip() or any(a <= m.start() < b for a, b in code):
                continue
            if resolve(target, old_rels, current) != old:
                continue
            name = posixpath.basename(new)
            full = "/" in target
            has_ext = target.strip().lower().endswith((".md", ".txt"))
            repl = new if full else name
            if not has_ext:
                repl = _noext(repl)
            if resolve(repl, new_rels, current) != new:
                repl = new if has_ext else _noext(new)
            edits.append((pos + m.start(1), pos + m.end(1), repl))
    for a, b, repl in reversed(edits):
        text = text[:a] + repl + text[b:]
    return text


def jira_keys(text):
    seen = []
    for m in JIRA.finditer(text):
        if m.group(1) not in NOT_JIRA and m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def safe_filename(title):
    name = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:80].rstrip(" .")
