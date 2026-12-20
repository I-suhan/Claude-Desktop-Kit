"""Windows stdio adapter. Print local settings without writing client files."""
import argparse
import json
import os
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent


def config(root):
    generate = runpy.run_path(str(HERE / "configure.py"))["entry"]
    settings = generate(root)
    item = settings["mcpServers"]["openai-sandbox"]
    item["args"][-2] = str(HERE / "desktop.py")
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config", action="store_true", help="Print this computer's MCP JSON")
    mode.add_argument("--check", action="store_true", help="Offline configuration check")
    mode.add_argument("--stdio", action="store_true", help="Run the sandbox MCP server")
    parser.add_argument("--session-root", help="Existing local-agent-mode-sessions directory")
    args = parser.parse_args()
    if args.config:
        print(json.dumps(config(args.session_root), ensure_ascii=True, indent=2))
        return
    if args.session_root is not None:
        if not args.check:
            parser.error("Use --session-root with --config or --check")
        os.environ.update(config(args.session_root)["mcpServers"]["openai-sandbox"]["env"])

    # Match the desktop setup when the parent did not pass the user's API key.
    if not os.environ.get("OPENAI_API_KEY", "").strip() and sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as env:
                value, _ = winreg.QueryValueEx(env, "OPENAI_API_KEY")
                if isinstance(value, str):
                    os.environ["OPENAI_API_KEY"] = value.strip()
        except OSError:
            pass

    sys.argv = [str(HERE / "sandbox.py"), "--check" if args.check else "--stdio"]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
