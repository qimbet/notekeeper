"""Outside-the-window behaviour through the real launcher. Run by tests/smoke.sh."""
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

P = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ["NOTES_ROOT"])
DATA = Path(os.environ["XDG_DATA_HOME"]) / "notesapp"
APP = str(P / "bin" / "notesapp")
failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail!r}"), flush=True)
    if not cond:
        failures.append(name)


def wait(fn, secs=25):
    end = time.time() + secs
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def row(rel, col):
    r = sqlite3.connect(DATA / "notes.db").execute(f"SELECT {col} FROM notes WHERE relpath=?", (rel,)).fetchone()
    return r[0] if r else None


def pids():
    out = []
    for d in Path("/proc").glob("[0-9]*"):
        try:
            if f"XDG_DATA_HOME={os.environ['XDG_DATA_HOME']}".encode() in (d / "environ").read_bytes().split(b"\0") \
                    and b"-m\0notesapp" in (d / "cmdline").read_bytes():
                out.append(int(d.name))
        except OSError:
            pass
    return out


def run(*args):
    return subprocess.run([APP, *args], timeout=30, capture_output=True, text=True)


watcher = subprocess.Popen([sys.executable, str(P / "tests" / "fake_watcher.py")], stdout=subprocess.PIPE, text=True)
time.sleep(1)
first = subprocess.Popen([APP, "--background"])
threading.Thread(target=first.wait, daemon=True).start()  # reap it, as a desktop session would
check("tray registers", watcher.stdout.readline().startswith("registered"))
time.sleep(3)
run(str(ROOT / "alpha.md"))
check("second launch is forwarded and opens", wait(lambda: row("alpha.md", "opened") == 1) and pids() == [first.pid], pids())

outside = ROOT.parent / "outside"
outside.mkdir()
(outside / "my plan.md").write_text("plan\n")
run(f"notes://open?path={str(outside / 'my plan.md').replace('/', '%2F').replace(' ', '%20')}")
check("notes:// imports into claude/", wait(lambda: (ROOT / "claude" / "my plan.md").exists()))
check("source path stored", row("claude/my plan.md", "source_path") == str(outside / "my plan.md"))
check("import is linked", wait(lambda: "test reason" in (ROOT / "claude" / "my plan.md").read_text()))

(outside / "loose.md").write_text("loose\n")
run(str(outside / "loose.md"))
time.sleep(1.5)
check("outside file is not copied or indexed",
      not list(ROOT.rglob("loose.md")) and row(str(outside / "loose.md"), "opened") is None)

# restart, triggered the way the menu does it
old = pids()
subprocess.run(["gdbus", "call", "--session", "-d", os.environ["NOTESAPP_ID"], "-o",
                "/" + os.environ["NOTESAPP_ID"].replace(".", "/"), "-m", "org.gtk.Actions.Activate",
                "restart", "[]", "{}"], check=True, capture_output=True)
check("restart relaunches", wait(lambda: pids() and pids() != old, 60), (old, pids()))
check("restart state consumed", wait(lambda: not (DATA / "restart.json").exists()))
log = (DATA / "restart-build.log").read_text()
check("restart rebuilt cleanly", "Error" not in log and (P / "build.old").exists(), log)

run("--quit")
check("quit stops it", wait(lambda: not pids()), pids())
watcher.kill()
for p in pids():
    os.kill(p, 15)
print(f"{len(failures)} failures")
