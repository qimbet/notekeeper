# notesapp
Vim-mode markdown notes for `~/apps/notes` (override: `NOTES_ROOT`). Python + GTK4 + WebKitGTK; CodeMirror, markdown-it.

- Install / update: `./install.sh` (undo: `./install.sh --remove`). Build only: `./build.sh`.
- Run: `bin/notesapp [--background|--capture|--relink [files]|--quit|file|notes://open?path=...]`
- Opening a `.md`/`.txt` file from `~/claude-workspace` or `/tmp/claude-*` (or any `notes://` link) copies it into the notes folder and tags it `#claude`. Edits go to the copy, not the original.
- Tests: `/usr/bin/python3 -m unittest discover -s tests -t .`, `tests/e2e.sh`, `TEST=smoke tests/e2e.sh` (hidden display, fake claude).
- Scrolling the editor or the preview scrolls the other to the same place.
- Defaults menu: sorting, AI organization (Claude naming and linking; while off, jobs wait and run when turned back on), Vim or standard editing. The "Vim: on/off" button above the editor changes only the current run.
- Data: `~/.local/share/notesapp` (database, UI state, conflict copies, restart log). Job queue is the `queue` table.
- Claude: `claude -p --model haiku` with no tools (`notesapp/claude.py`). Failed calls stay queued and retry on next start, window show or note close.
- Ctrl+N (window focused): save and close the current note, start a new one (same as Super+Shift+N).
- Tags: typed in the Tags field (see below). In the Tags menu, "Only" shows notes with all chosen tags and "Hide" removes notes with any.
- Search: every word must match. Results are grouped by title, then tags, then body; a note is listed once, in the first group it fits. This replaces the spec's Title/Contents switch and Ctrl+T.
- Editor fields: title, tags (comma separated), body. Tab or Enter moves on, Shift+Tab back, Ctrl+T jumps to tags. A title you type names a new note with no Claude call; Claude only fills an empty title. Claude never writes tags. Its links are in the "Claude's links" drawer.
- Related section: the last `## Related` heading to the end of the file. A relink replaces only the lines it added.

## Differences from the spec
- Spec sections 6-8 are missing: no work-journal task links. Jira keys are matched by regex.
- Captures open in the app window, not an external editor.
- Wayland: restart restores window size, not position.

## Colours
Hues and saturation come live from `../seasonal-theme/palette.json` (Restart to pick up edits).
The palette is its own repo: [qimbet/seasonal-theme](https://github.com/qimbet/seasonal-theme).
Clone it next to this folder, under the name `seasonal-theme`; without it the app uses fallback colours.
`web/src/style.css` only sets lightness. The app icon is a fixed colour.

## Deleting
In the list, Delete turns into "Confirm deletion?"; a second click (or a double-click) moves the note to the
trash. The Del key still opens a dialog.

## Where tags are kept
Tags are stored in the app database (`~/.local/share/notesapp/notes.db`), not in the `.md` file, and follow a
rename made in the app. A file moved or renamed outside the app loses them. A `#tag` line already in a file
still counts, and is removed from the file the next time you change that note. This replaces the on-disk
format described above.

Ctrl+F jumps to the search box (as does Ctrl+P). In the editor this replaces vim's Ctrl+F page-down.
Notes save at every space or newline, 1 second after you stop typing, and every 10 seconds regardless.
