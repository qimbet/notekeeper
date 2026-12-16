#!/bin/sh
# Desktop entry, autostart, notes:// and .md handlers, Super+Shift+N capture. "install.sh --remove" undoes it.
set -e
P=$(dirname "$(readlink -f "$0")")
ID=local.notesapp.App
APPS=$HOME/.local/share/applications/$ID.desktop
AUTO=$HOME/.config/autostart/$ID.desktop
ICON=$HOME/.local/share/icons/hicolor/scalable/apps/$ID.svg
KEY=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/notesapp/
SCHEMA=org.gnome.settings-daemon.plugins.media-keys

keybinding() {  # add|remove our path in GNOME's list, leaving the others alone
  /usr/bin/python3 - "$1" "$KEY" "$SCHEMA" <<'PY'
import sys
from gi.repository import Gio
op, key, schema = sys.argv[1:]
s = Gio.Settings.new(schema)
paths = [p for p in s.get_strv("custom-keybindings") if p != key]
s.set_strv("custom-keybindings", paths + [key] if op == "add" else paths)
Gio.Settings.sync()
PY
}

if [ "$1" = "--remove" ]; then
  rm -f "$APPS" "$AUTO" "$ICON"
  keybinding remove
  sed -i "s/$ID\.desktop;\{0,1\}//g; /^[^=]*=$/d" "$HOME/.config/mimeapps.list"
  exit 0
fi

"$P/build.sh"
mkdir -p "$(dirname "$APPS")" "$(dirname "$AUTO")" "$(dirname "$ICON")"
cp "$P/icon.svg" "$ICON"
entry() {
  printf '[Desktop Entry]\nType=Application\nName=Notes\nComment=Markdown notes with vim keys\nIcon=%s\nExec=%s\nTerminal=false\n' "$ID" "$1"
}
{ entry "$P/bin/notesapp %u"; printf 'Categories=Utility;TextEditor;\nMimeType=text/markdown;text/plain;x-scheme-handler/notes;\nStartupNotify=true\n'; } > "$APPS"
{ entry "$P/bin/notesapp --background"; printf 'X-GNOME-Autostart-enabled=true\n'; } > "$AUTO"
update-desktop-database "$(dirname "$APPS")" 2>/dev/null || true
xdg-mime default $ID.desktop text/markdown text/plain x-scheme-handler/notes
keybinding add
K="$SCHEMA.custom-keybinding:$KEY"
gsettings set "$K" name 'New note (Notes)'
gsettings set "$K" command "$P/bin/notesapp --capture"
gsettings set "$K" binding '<Super><Shift>n'
