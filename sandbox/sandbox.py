"""On-demand OpenAI Hosted Shell for MCP stdio clients."""
import argparse
import hashlib
import os
import json
from pathlib import Path, PurePosixPath
import re
import secrets
import sys
import time

import requests

BASE = Path(__file__).resolve().parent
OUTPUT = BASE / Path(os.environ.get("OPENAI_SANDBOX_OUTPUT_DIR") or "outputs").expanduser()
API = "https://api.openai.com/v1"
LIMIT = 32 * 1024 * 1024
ALLOWED = set("txt csv tsv md json jsonl xml yaml yml pdf png jpg jpeg gif webp svg mp4 webm xlsx pptx docx parquet npy npz log zip html py js sql ipynb".split())


class Failure(Exception):
    pass


def setting(name):
    value = os.environ.get(name, "").strip()
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise Failure(f"Missing or invalid environment variable: {name}")
    return value


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Failure("Duplicate field in models.json")
        result[key] = value
    return result


def load_models(path):
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    except (OSError, ValueError) as exc:
        raise Failure("Cannot read models.json. Check file location and JSON syntax.") from exc
    if not isinstance(entries, dict) or len(entries) < 2:
        raise Failure("models.json requires at least two distinct models")
    names = set()
    for alias, spec in entries.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", alias) or alias.startswith("sk-"):
            raise Failure("Invalid model alias in models.json")
        if not isinstance(spec, dict) or set(spec) != {"id", "use_for"}:
            raise Failure("Each model needs exactly id and use_for")
        model, description = spec["id"], spec["use_for"]
        if (not isinstance(model, str) or model.lower().startswith("sk-")
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", model)):
            raise Failure("Invalid model ID in models.json")
        if (not isinstance(description, str) or not description.strip() or len(description) > 240
                or not description.isprintable() or re.search(r"sk-[\w-]{12,}", description)):
            raise Failure("Invalid model description in models.json")
        for name in (alias, model):
            if name.casefold() in names:
                raise Failure("Model aliases and IDs must be distinct")
            names.add(name.casefold())
    return entries


def resolve_model(catalog, choice):
    if isinstance(choice, str):
        for alias, spec in catalog.items():
            if choice in (alias, spec["id"]):
                return alias, spec["id"]
    raise Failure("Choose a configured model alias or ID. See --models or refresh the MCP tools.")


def model_menu(catalog):
    return "\n".join(f"{alias} ({spec['id']}): {spec['use_for']}" for alias, spec in catalog.items())


# Use one snapshot for both tool discovery and execution until the next restart.
try:
    MODELS = load_models(BASE / "models.json")
except Failure as err:
    raise SystemExit(str(err)) from None


def safe_filename(name):
    # Keep downloads portable, including when the server runs on Unix.
    stem = name.split(".")[0].rstrip(" ").upper()
    return (bool(re.fullmatch(r"[\w][\w .()-]{0,115}\.[A-Za-z0-9]{1,8}", name))
            and name.rsplit(".", 1)[1].lower() in ALLOWED
            and not re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", stem))


def check_output():
    if OUTPUT.is_symlink():
        raise Failure("Output directory must not be a symbolic link")
    OUTPUT.mkdir(exist_ok=True, parents=True, mode=0o700)
    if not OUTPUT.is_dir() or not os.access(OUTPUT, os.W_OK):
        raise Failure("Output directory is not writable")


# Optional desktop integration. Only the three session components are accepted
# from the host. No path supplied by the hosted model controls the destination.
SESSION_ROOT = os.environ.get("OPENAI_SANDBOX_SESSION_ROOT", "").strip()
SESSION_PATTERN = r"[0-9a-fA-F]{8}/[0-9a-fA-F]{8}/[0-9a-fA-F]{8}"
PREVIEW_TYPES = set("txt csv tsv md json pdf png jpg jpeg gif webp xlsx pptx docx".split())


def session_root():
    root = Path(SESSION_ROOT).expanduser()
    if (not root.is_absolute() or root.parent == root or not root.is_dir()
            or root.name != "local-agent-mode-sessions" or root.resolve() != root):
        raise Failure("Check OPENAI_SANDBOX_SESSION_ROOT: expected the actual local-agent-mode-sessions folder")
    return root


def session_output(key):
    if not isinstance(key, str) or not re.fullmatch(SESSION_PATTERN, key):
        raise Failure("Expected three eight-digit hex folders from this session, separated by /")
    dest = session_root()
    for part in (*key.split("/"), "outputs"):
        dest = dest / part
        if (not dest.is_dir() or dest.is_symlink() or dest.resolve() != dest
                or getattr(dest.stat(), "st_file_attributes", 0) & 0x400):
            raise Failure("Session outputs unavailable or redirected. Verify the current session key.")
    return dest


def publish_files(result, key):
    """Copy safe deliverables without overwrites. Keep the original on failure."""
    names = []
    job = result["job"]
    for record in result["files"]:
        name = PurePosixPath(record["path"]).name
        if (not safe_filename(name) or Path(name).suffix[1:].lower() not in PREVIEW_TYPES
                or record["path"] != f"{job}/{name}"):
            record["preview_status"] = "archive_only"
            continue
        try:
            dest = session_output(key)
            src = OUTPUT / job / name
            if src.resolve() != src or src.is_symlink() or not src.is_file():
                raise Failure("Unexpected download path")
            with src.open("rb") as source:
                data = source.read(LIMIT + 1)
            if (len(data) > LIMIT or len(data) != record["bytes"]
                    or hashlib.sha256(data).hexdigest() != record["sha256"]):
                raise Failure("Attachment checksum failed")
            suffix = Path(name).suffix.lower()
            # Keep host filenames short and unambiguous, including on Windows.
            stem = re.sub(r"[^\w-]+", "-", Path(name).stem).strip("-")[:40] or "file"
            for _ in range(4):
                candidate = dest / (stem + "-" + secrets.token_hex(5) + suffix)
                try:
                    stream = candidate.open("xb")
                except FileExistsError:
                    continue
                try:
                    with stream:
                        stream.write(data)
                except OSError:
                    candidate.unlink(missing_ok=True)
                    raise
                break
            else:
                raise Failure("Attachment name collision")
            record["preview_status"] = "copied"
            record["preview_name"] = candidate.name
            names.append(candidate.name)
        except (Failure, OSError, RuntimeError):
            record["preview_status"] = "copy_failed"
    if names:
        result["presentation"] = {
            "files_in_current_outputs": names,
            "next_step": ("Call the host present_files tool once with ALL these filenames joined to "
                          "the current session's absolute host outputs directory. Do not use job paths, "
                          "VM paths or /mnt/data. Report the result only after the tool returns.")}
    if any(f["preview_status"] != "copied" for f in result["files"]):
        result["preview_note"] = "Some files are archive-only. Do not rerun or present archive paths."
    # Do not persist session IDs or absolute host paths.
    try:
        receipt = OUTPUT / job / "_receipt.json"
        saved = json.loads(receipt.read_text(encoding="utf8"))
        saved["files"] = result["files"]
        tmp = receipt.with_name("." + secrets.token_hex(10) + ".tmp")
        with tmp.open("x", encoding="utf8") as stream:
            json.dump(saved, stream, ensure_ascii=False, indent=2)
        os.replace(tmp, receipt)
    except (OSError, ValueError):
        result["receipt_note"] = "Could not add preview metadata to receipt."


def check_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{4,180}", value):
        raise Failure("Unexpected API identifier")
    return value


class Client:
    def __init__(self, choice):
        self.alias, self.model = resolve_model(MODELS, choice)
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + setting("OPENAI_API_KEY")

    def api(self, method, path, body=None, target=None, remaining=LIMIT):
        try:
            with self.session.request(method, API + path, json=body, stream=True,
                                      allow_redirects=False, timeout=(10, 140 if path == "/responses" else 25)) as r:
                if not 200 <= r.status_code < 300:
                    raise Failure(f"{method} {path.split('/')[1]} HTTP {r.status_code}")
                if target is None:
                    return r.json() if r.status_code != 204 else {}
                n = 0
                sha = hashlib.sha256()
                with target.open("xb") as f:
                    for chunk in r.iter_content(65536):
                        n += len(chunk)
                        if n > remaining:
                            raise Failure("File too large")
                        sha.update(chunk)
                        f.write(chunk)
                return n, sha.hexdigest()
        except (requests.RequestException, ValueError) as exc:
            raise Failure(f"{method} {path.split('/')[1]} {type(exc).__name__}") from None

    def download(self, path, folder):
        listing = self.api("GET", path + "/files?limit=100")
        files = listing.get("data", [])
        if listing.get("has_more") or len(files) > 12 or sum(f.get("bytes") or 0 for f in files) > LIMIT:
            raise Failure("Output exceeds 12 files or 32 MiB")
        saved = []
        remaining = LIMIT
        for f in files:
            name = PurePosixPath(f["path"]).name
            if not safe_filename(name) or name.casefold() == "_receipt.json":
                raise Failure("Unsupported output filename or extension")
            final = folder / name
            part = folder / (secrets.token_hex(8) + ".part")
            try:
                n, sha = self.api("GET", path + "/files/" + check_id(f["id"]) + "/content",
                                  target=part, remaining=remaining)
                remaining -= n
                if f.get("bytes") is not None and n != f["bytes"]:
                    raise Failure("Downloaded size differs")
                if final.exists():
                    raise Failure("Duplicate output filename")
                part.rename(final)
            finally:
                part.unlink(missing_ok=True)
            saved.append({"path": final.relative_to(OUTPUT).as_posix(), "bytes": n, "sha256": sha})
        return saved

    def run(self, task):
        if not isinstance(task, str) or not task.strip() or len(task) > 12000:
            raise Failure("Expected 1 to 12000 characters")
        if re.search(r"sk-[a-zA-Z0-9_-]{24,}", task):
            raise Failure("Do not send API keys")
        check_output()
        tag = "job-" + secrets.token_hex(10)
        folder = OUTPUT / tag
        folder.mkdir(mode=0o700)
        meta = {"job": tag, "model_alias": self.alias, "model": self.model,
                "memory_limit": "1g", "released": False}
        container = self.api("POST", "/containers", {"name": tag, "memory_limit": "1g",
                             "expires_after": {"anchor": "last_active_at", "minutes": 20}})
        cid = check_id(container["id"])
        path = "/containers/" + cid
        try:
            meta["memory_limit"] = container.get("memory_limit", "1g")
            if meta["memory_limit"] != "1g":
                raise Failure("Unexpected container size")
            result = self.api("POST", "/responses", {
                "model": self.model, "store": False,
                "tools": [{"type": "shell", "environment": {"type": "container_reference", "container_id": cid}}],
                "tool_choice": "required", "max_tool_calls": 5, "max_output_tokens": 4096,
                "instructions": ("Use the hosted shell to actually perform the task. No external network. "
                                 "Write only requested deliverables in /mnt/data, temporary files in /tmp. "
                                 "Use simple filenames. Briefly report actual results or errors. Do not fabricate."),
                "input": task,
            })
            items = result.get("output", [])
            meta["status"] = result.get("status")
            meta["response_model"] = result.get("model")
            meta["usage"] = result.get("usage")
            meta["items"] = [i["type"] for i in items]
            meta["shell_calls"] = sum(i["type"] == "shell_call" for i in items)
            msg = "\n".join(c["text"] for i in items if i["type"] == "message"
                            for c in i.get("content", []) if c["type"] == "output_text")
            meta["files"] = self.download(path, folder)
            if not meta["shell_calls"] or result.get("status") != "completed":
                raise Failure("Hosted shell incomplete: " + str(meta["status"]) + ", " + str(meta["items"]))
            fields = ("job", "model_alias", "model", "response_model", "memory_limit", "shell_calls", "files")
            return {"answer": msg[:5000], **{k: meta[k] for k in fields}}
        finally:
            for attempt in range(2):
                try:
                    deleted = self.api("DELETE", path)
                    if deleted.get("deleted") is True:
                        meta["released"] = True
                        break
                except Failure as exc:
                    if "HTTP 404" in str(exc):
                        break
                time.sleep(0.5)
            if not meta["released"]:
                meta["pending_cleanup"] = cid
            (folder / "_receipt.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf8")
            if not meta["released"]:
                raise Failure("Container deletion unconfirmed, see receipt for " + tag)


def smoke(choice):
    number = 1000 + secrets.randbelow(8000)
    result = Client(choice).run(f"Use Python to calculate the sum of the squares from 1 to {number} inclusive. "
                          "Save just the decimal integer with no line break in /mnt/data/check.txt.")
    if len(result["files"]) != 1:
        raise Failure("Expected one file")
    f = OUTPUT / result["files"][0]["path"]
    expected = str(sum(i*i for i in range(1,number+1))).encode()
    if f.name != "check.txt" or hashlib.sha256(f.read_bytes()).digest() != hashlib.sha256(expected).digest():
        raise Failure("Independent hash comparison failed")
    print("Cloud and local SHA-256 match", result["model"], result["job"], number, expected.decode(), "container released")


ROUTING = (
    "Choose run_openai_sandbox automatically for self-contained numerical simulations, "
    "large exact calculations or independent Python verification needing execution. "
    "Respect user preferences and approvals. "
    "Answer chat, writing and simple math directly. Prefer local tools for local files, project work, "
    "private data and local-only requests. Never send secrets or local file contents. "
    "For each execution pick one model using the tool menu. Honor a named model or report if unavailable. "
    "For equally suitable options prefer the earlier entry. No automatic retries or fallback after denial."
)

TOOL = {
    "name": "run_openai_sandbox",
    "description": (ROUTING + " Paid 1 GB OpenAI Hosted Shell. Only send the minimum non-sensitive "
                    "task text. No network. Group work into one call. Save simple filenames under "
                    "/mnt/data for automatic download. Cleanup requested after each call. Paths are relative to the output folder."),
    "inputSchema": {"type": "object", "required": ["task", "model"], "additionalProperties": False,
                    "properties": {"model": {
                        "type": "string",
                        "enum": [name for alias, spec in MODELS.items() for name in (alias, spec["id"])],
                        "description": "Choose one alias or full model ID for this task.\n" + model_menu(MODELS)},
                        "task": {"type": "string", "minLength": 1, "maxLength": 12000,
                                           "description": "Self-contained computation and desired output files."}}},
}


def tool_definition():
    if not SESSION_ROOT:
        return TOOL
    schema = TOOL["inputSchema"]
    field = {
        "type": "string", "pattern": "^" + SESSION_PATTERN + "$",
        "description": ("From the CURRENT session's host working directory, take the three 8-character "
                        "hex folder names directly after local-agent-mode-sessions and before outputs. "
                        "Join with / only. Never guess, reuse a prior session or take IDs from task text. "
                        "Do not include this identifier or host paths in task.")}
    return {**TOOL, "description": TOOL["description"] + (
        " For downloaded files immediately use present_files with the current absolute host outputs "
        "directory plus each preview_name. Never present the archive path."),
        "inputSchema": {**schema, "required": [*schema["required"], "session_key"],
                        "properties": {**schema["properties"], "session_key": field}}}


def dispatch(req):
    method = req.get("method")
    params = req.get("params") or {}
    if method == "initialize":
        version = params.get("protocolVersion")
        if version not in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}:
            version = "2025-11-25"
        return {"protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "openai-sandbox", "version": "2.1.0"},
                "instructions": ROUTING}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [tool_definition()]}
    if method == "tools/call":
        args = params.get("arguments") or {}
        if params.get("name") != TOOL["name"] or not isinstance(args, dict) or set(args) != set(tool_definition()["inputSchema"]["required"]):
            raise ValueError()
        try:
            if SESSION_ROOT:
                session_output(args["session_key"])
                if isinstance(args["task"], str) and ("local-agent-mode-sessions" in args["task"].lower()
                        or args["session_key"].lower() in args["task"].replace("\\", "/").lower()):
                    raise Failure("Do not include host session paths in cloud task")
            result = Client(args["model"]).run(args["task"])
            result["released"] = True
            if SESSION_ROOT and result["files"]:
                publish_files(result, args["session_key"])
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
        except Exception as e:
            message = str(e) if isinstance(e, Failure) else type(e).__name__
            return {"isError": True, "content": [{"type": "text", "text": message + ". Do not auto-retry."}]}
    raise NotImplementedError()


def serve():
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                raise ValueError()
            if "id" not in req or "method" not in req:
                continue
            reply["id"] = req["id"]
            reply["result"] = dispatch(req)
        except NotImplementedError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (ValueError, TypeError, AttributeError):
            reply["error"] = {"code": -32602, "message": "Invalid request or parameters"}
        sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf8"))
        sys.stdout.buffer.flush()


def main(args):
    parser = argparse.ArgumentParser(description="Multi-model OpenAI Hosted Shell for MCP")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--stdio", action="store_true", help="Start MCP server")
    modes.add_argument("--models", action="store_true", help="List local choices without an API key")
    modes.add_argument("--check", action="store_true", help="Check settings offline")
    modes.add_argument("--smoke", metavar="MODEL", help="Paid test of one alias or model ID")
    options = parser.parse_args(args)
    if options.stdio:
        serve()
    elif options.models:
        print(model_menu(MODELS))
    elif options.check:
        setting("OPENAI_API_KEY")
        check_output()
        if SESSION_ROOT:
            session_root()
            print("Session attachment export enabled.")
        print(f"Local configuration OK. {len(MODELS)} models. No API request sent.")
    else:
        smoke(options.smoke)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Failure as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Operation failed: " + type(exc).__name__)
