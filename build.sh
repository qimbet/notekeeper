#!/bin/sh
# Build into build.new and swap it in only if every step works.
set -e
P=$(dirname "$(readlink -f "$0")")
export PATH="$P/.tools/node/bin:$PATH"
rm -rf "$P/build.new"
mkdir -p "$P/build.new/web"
(cd "$P/web" && node build.mjs "$P/build.new/web")
cp -r "$P/notesapp" "$P/build.new/notesapp"
/usr/bin/python3 -m compileall -q "$P/build.new/notesapp"
PYTHONPATH="$P/build.new" /usr/bin/python3 -P -c 'import notesapp.app'
rm -rf "$P/build.old"
[ -d "$P/build" ] && mv "$P/build" "$P/build.old"
mv "$P/build.new" "$P/build"
