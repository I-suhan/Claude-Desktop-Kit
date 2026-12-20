"""Print a local MCP client configuration. No file edits and no credentials."""
import argparse
import json
from pathlib import Path
import sys


def entry(session_root=None):
    script = Path(__file__).resolve().with_name("sandbox.py")
    if not script.is_file():
        raise SystemExit("Missing sandbox.py next to configure.py")
    # Preserve a virtual environment's executable path, even if it is a symlink.
    item = {
        "command": sys.executable,
        "args": ["-I", "-X", "utf8", str(script), "--stdio"],
    }
    if session_root is not None:
        root = Path(session_root).expanduser().resolve()
        if root.name != "local-agent-mode-sessions" or not root.is_dir():
            raise SystemExit("Choose the existing local-agent-mode-sessions directory for the client profile.")
        item["env"] = {"OPENAI_SANDBOX_SESSION_ROOT": str(root)}
    return {"mcpServers": {"openai-sandbox": item}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-root", help="Opt into attachment copies for a trusted desktop profile")
    print(json.dumps(entry(parser.parse_args().session_root), indent=2, ensure_ascii=True))
