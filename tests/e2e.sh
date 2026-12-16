#!/bin/sh
P=$(dirname "$(dirname "$(readlink -f "$0")")")
T=$(mktemp -d)
mkdir -p "$T/notes" "$T/data" "$T/bin" "$T/run" "$T/config" "$T/cache"; chmod 700 "$T/run"
export SHOTS="${SHOTS:-$T}" NOTES_ROOT="$T/notes"
ALPHA='# Alpha

Math: $E=mc^2$

## Related
- [[beta]]
'
export ALPHA
printf '%s' "$ALPHA" > "$T/notes/alpha.md"
# command substitution and printf keep the exact bytes the test compares against
printf '# Beta\nsee [[alpha]]\n' > "$T/notes/beta.md"
printf '# Gamma\nmore\n' > "$T/notes/gamma.md"
cat > "$T/bin/claude" <<'F'
#!/usr/bin/python3
import json, sys
p = sys.stdin.read()
a = sys.argv
schema = json.loads(a[a.index("--json-schema") + 1])
out = {"title": "Fake Title"} if "title" in schema["properties"] else {"links": [{"path": "gamma.md", "reason": "test reason"}]}
print(json.dumps({"is_error": False, "structured_output": out}))
F
chmod +x "$T/bin/claude"
env -u WAYLAND_DISPLAY -u DISPLAY -u DBUS_SESSION_BUS_ADDRESS PATH="$T/bin:$PATH" XDG_RUNTIME_DIR="$T/run" \
  XDG_DATA_HOME="$T/data" XDG_CONFIG_HOME="$T/config" XDG_CACHE_HOME="$T/cache" \
  NOTESAPP_ID=local.notesapp.Test NOTESAPP_PROJECT="$P" PYTHONPATH="$P/build" GSETTINGS_BACKEND=memory \
  timeout 150 dbus-run-session -- mutter --headless --wayland --no-x11 --virtual-monitor 1400x900 -- \
  /usr/bin/python3 "$P/tests/${TEST:-e2e}.py" 2>"$T/err.log" | tee "$T/out.log"
grep -E "Traceback|Error|CONSOLE" "$T/err.log" | grep -v dbus | head -30
grep -q '^0 failures' "$T/out.log"; rc=$?
[ "$SHOTS" = "$T" ] || rm -rf "$T"
exit $rc
