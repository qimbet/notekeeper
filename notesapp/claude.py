"""One headless Haiku call with no tools, so note text can't make it do anything."""
import json
import os
import shutil
import subprocess


class Unavailable(Exception):
    """No tokens, offline, not logged in, not installed: try again later."""


class BadReply(Exception):
    pass


def ask(system, prompt, schema, cwd):
    exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDECODE")}
    cmd = [exe, "-p", "--model", "haiku", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
           "--no-session-persistence", "--output-format", "json",
           "--system-prompt", system, "--json-schema", json.dumps(schema)]
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=120, cwd=cwd, env=env)
        out = json.loads(r.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        raise Unavailable(str(e)[:200])
    if r.returncode or out.get("is_error"):
        raise Unavailable(str(out.get("result") or r.stderr)[:200])
    data = out.get("structured_output")
    if not isinstance(data, dict):
        raise BadReply(str(out.get("result"))[:200])
    return data
