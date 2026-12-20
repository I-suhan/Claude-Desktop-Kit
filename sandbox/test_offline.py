"""Local protocol and cleanup tests. No credentials or network needed."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox as app

# Tests always use a synthetic root, even if a real client is configured.
app.SESSION_ROOT = ""


class FakeClient(app.Client):
    def __init__(self, filename="demo.txt", fail=False):
        self.alias = next(iter(app.MODELS))
        self.model = app.MODELS[self.alias]["id"]
        self.filename = filename
        self.fail = fail
        self.calls = []

    def api(self, method, path, body=None, target=None, remaining=app.LIMIT):
        self.calls.append((method, path))
        if method == "DELETE":
            return {"deleted": True}
        if path == "/containers":
            assert body["memory_limit"] == "1g"
            return {"id": "cntr_demo", "memory_limit": "1g"}
        if path == "/responses":
            if self.fail:
                raise app.Failure("simulated upstream error")
            assert body["tools"][0]["environment"]["container_id"] == "cntr_demo"
            return {"status": "completed", "output": [{"type": "shell_call"}]}
        if path.endswith("/content"):
            assert target.parent.parent == app.OUTPUT
            target.write_bytes(b"hello")
            return 5, app.hashlib.sha256(b"hello").hexdigest()
        return {"data": [{"path": "/mnt/data/" + self.filename, "id": "cfile_demo", "bytes": None}]}


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name).resolve() / "outputs"
        p = patch.object(app, "OUTPUT", self.output)
        p.start()
        self.addCleanup(p.stop)

    def test_portable_config_and_handshake(self):
        with tempfile.TemporaryDirectory() as cwd:
            env = {k:v for k,v in os.environ.items() if not k.startswith("OPENAI_")}
            env["OPENAI_API_KEY"] = "dummy-do-not-copy"
            config = subprocess.check_output([sys.executable, "-I", str(app.BASE / "configure.py")],
                                             cwd=cwd, env=env, timeout=10, text=True)
            self.assertNotIn("dummy-do-not-copy", config)
            entry = json.loads(config)["mcpServers"]["openai-sandbox"]
            self.assertEqual(entry["command"], sys.executable)
            self.assertTrue(Path(entry["args"][-2]).is_absolute())
            call = {"jsonrpc":"2.0","id":1,"method":"tools/list"}
            proc = subprocess.run([entry["command"], *entry["args"]], cwd=cwd, env=env,
                                  input=json.dumps(call)+"\n", text=True, check=True,
                                  capture_output=True, timeout=10)
            self.assertEqual(json.loads(proc.stdout)["result"]["tools"][0]["name"], app.TOOL["name"])
            self.assertEqual(list(Path(cwd).iterdir()), [])

    def test_credentials_and_model(self):
        alias = next(iter(app.MODELS))
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(app.Failure):
                app.Client(alias)
            os.environ["OPENAI_API_KEY"] = "dummy"
            with patch.object(app.requests.Session, "request", side_effect=AssertionError("Network")):
                client = app.Client(alias)
                self.assertEqual(client.model, app.MODELS[alias]["id"])
                self.assertEqual(client.session.headers["Authorization"], "Bearer dummy")
                client.session.close()

    def test_catalog_validation(self):
        file = self.output.parent / "models.json"
        a = {"id":"model-a", "use_for":"Short tasks"}
        b = {"id":"model-b", "use_for":"Analysis"}
        with self.assertRaises(app.Failure):
            app.load_models(file)
        for text in ["{", "[]", "{}", '{"a":1,"a":2}', json.dumps({"a":a}),
                     json.dumps({"a":a,"b":a}), json.dumps({"model-b":a,"b":b}),
                     json.dumps({"a":a,"b":{"id":"model-b"}}),
                     json.dumps({"a":a,"b":dict(b, id="sk-test")}),
                     json.dumps({"a":a,"b":dict(b, use_for="")})]:
            file.write_text(text, encoding="utf8")
            with self.assertRaises(app.Failure):
                app.load_models(file)
        file.write_text(json.dumps({"first":a,"second":b}), encoding="utf-8-sig")
        self.assertEqual(app.load_models(file), {"first":a,"second":b})

    def test_tool_model_choices(self):
        tool, = app.dispatch({"method":"tools/list"})["tools"]
        schema = tool["inputSchema"]
        self.assertEqual(set(schema["required"]), {"task","model"})
        field = schema["properties"]["model"]
        expected = set(app.MODELS) | {v["id"] for v in app.MODELS.values()}
        self.assertEqual(set(field["enum"]), expected)
        for spec in app.MODELS.values():
            self.assertIn(spec["use_for"], field["description"])

    def test_every_model_reaches_responses(self):
        def api(client, method, path, body=None):
            if method == "DELETE":
                return {"deleted":True}
            if path == "/containers":
                return {"id":"cntr_mock","memory_limit":"1g"}
            if path == "/responses":
                sent.append(body["model"])
                return {"status":"completed","model":"snapshot-version","output":[{"type":"shell_call"}]}
            return {"data":[]}

        with patch.dict(os.environ, {"OPENAI_API_KEY":"dummy"}), patch.object(app.Client,"api",api):
            for alias, spec in app.MODELS.items():
                for choice in (alias, spec["id"]):
                    sent = []
                    result = app.dispatch({"method":"tools/call","params":{
                        "name":app.TOOL["name"], "arguments":{"task":"example","model":choice}}})
                    self.assertFalse(result.get("isError"))
                    response = json.loads(result["content"][0]["text"])
                    self.assertEqual(sent, [spec["id"]])
                    receipt = json.loads((self.output/response["job"]/"_receipt.json").read_text(encoding="utf8"))
                    for obj in (receipt, response):
                        self.assertEqual(obj["model_alias"], alias)
                        self.assertEqual(obj["model"], spec["id"])
                        self.assertEqual(obj["response_model"], "snapshot-version")
                        self.assertTrue(obj["released"])

    def test_no_implicit_model_or_retry(self):
        with patch.object(app.requests, "Session") as session:
            params = {"name":app.TOOL["name"],"arguments":{"task":"example"}}
            with self.assertRaises(ValueError):
                app.dispatch({"method":"tools/call","params":params})
            for choice in (None, [], "", "invalid/model"):
                params["arguments"]["model"] = choice
                result = app.dispatch({"method":"tools/call","params":params})
                self.assertTrue(result["isError"])
            session.assert_not_called()
            self.assertFalse(self.output.exists())
        fake = FakeClient(fail=True)
        with self.assertRaises(app.Failure):
            fake.run("sample")
        self.assertEqual([p for m,p in fake.calls if m == "POST"], ["/containers","/responses"])
        self.assertEqual(fake.calls[-1][0],"DELETE")

    def test_cli_no_key(self):
        env = {k:v for k,v in os.environ.items() if not k.startswith("OPENAI_")}
        cmd = [sys.executable, "-I", "-X", "utf8", str(app.BASE/"sandbox.py")]
        out = subprocess.check_output(cmd+["--models"],env=env,encoding="utf8")
        self.assertEqual(out.strip(), app.model_menu(app.MODELS).strip())
        for args in (["--smoke"], ["--smoke","invalid/model"], ["--check"]):
            self.assertNotEqual(subprocess.run(cmd+args,env=env,capture_output=True).returncode,0)

    def test_stdio(self):
        calls = [{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}},
                 {"jsonrpc":"2.0","method":"notifications/initialized"},
                 {"jsonrpc":"2.0","id":2,"method":"tools/list"}]
        proc = subprocess.run([sys.executable, "-I", str(app.BASE/"sandbox.py"), "--stdio"],
                              input="".join(json.dumps(c)+"\n" for c in calls), text=True,
                              timeout=8, check=True, capture_output=True)
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["id"] for r in rows], [1,2])
        self.assertEqual(rows[1]["result"]["tools"][0]["name"], "run_openai_sandbox")

    def test_automatic_choice_before_tool_discovery(self):
        with patch.object(app, "Client", side_effect=AssertionError("Unexpected API client")):
            init = app.dispatch({"method": "initialize", "params": {"protocolVersion":"2025-11-25"}})
            tool, = app.dispatch({"method": "tools/list"})["tools"]
            rules = init["instructions"]
            self.assertIn(rules, tool["description"])
            for phrase in (tool["name"], "automatically", "simple math", "local files",
                           "local-only", "approvals", "Never send secrets"):
                self.assertIn(phrase, rules)
            self.assertNotIn("only when the user explicitly", tool["description"].lower())
            self.assertFalse(self.output.exists())

    def test_reject_bad_input(self):
        fake = FakeClient()
        for text in (" ", "a"*12001, "sk-"+"a"*30):
            with self.assertRaises(app.Failure):
                fake.run(text)
        self.assertEqual(fake.calls, [])

    def test_download_without_declared_size(self):
        fake = FakeClient()
        result = fake.run("demo")
        self.assertEqual((self.output / result["files"][0]["path"]).read_bytes(), b"hello")
        self.assertFalse(Path(result["files"][0]["path"]).is_absolute())
        report = (self.output / result["job"] / "_receipt.json").read_text(encoding="utf8")
        self.assertNotIn(str(self.output), json.dumps(json.loads(report), ensure_ascii=False))
        self.assertTrue(json.loads(report)["released"])
        self.assertEqual(fake.calls[-1], ("DELETE","/containers/cntr_demo"))

    def test_release_on_failure(self):
        for fake in (FakeClient(fail=True), FakeClient("bad.exe"), FakeClient("CON.txt"),
                     FakeClient("_receipt.json"), FakeClient("a:b.txt")):
            with self.assertRaises(app.Failure):
                fake.run("demo")
            self.assertEqual(fake.calls[-1], ("DELETE","/containers/cntr_demo"))

    def test_unconfirmed_cleanup(self):
        class Pending(FakeClient):
            def api(self, method, *args, **kwargs):
                if method == "DELETE":
                    return {"deleted": False}
                return super().api(method, *args, **kwargs)
        with patch.object(app.time, "sleep"):
            with self.assertRaisesRegex(app.Failure, "deletion unconfirmed"):
                Pending().run("example-task-text")
        data = next(self.output.glob("*/_receipt.json")).read_text(encoding="utf8")
        self.assertNotIn("example-task-text", data)
        self.assertFalse(json.loads(data)["released"])
        self.assertEqual(json.loads(data)["pending_cleanup"], "cntr_demo")

    def test_mcp_success(self):
        fake = FakeClient()
        with patch.object(app, "Client", return_value=fake):
            res = app.dispatch({"method":"tools/call", "params":{"name":app.TOOL["name"],
                                                                 "arguments":{"task":"example","model":fake.alias}}})
        self.assertFalse(res.get("isError"))
        value = json.loads(res["content"][0]["text"])
        self.assertEqual(value["files"][0]["path"], value["job"] + "/demo.txt")
        self.assertTrue(value["released"])
        self.assertEqual([m for m,_ in fake.calls], ["POST","POST","GET","GET","DELETE"])

    def enable_sessions(self):
        root = self.output.parent / "local-agent-mode-sessions"
        key = "abc123ef/00000000/01234567"
        current = root / key / "outputs"
        current.mkdir(parents=True)
        option = patch.object(app, "SESSION_ROOT", str(root))
        option.start()
        self.addCleanup(option.stop)
        return key, current

    def test_preview_files_are_session_scoped(self):
        key, current = self.enable_sessions()
        other = current.parent.parent / "88776655" / "outputs"
        other.mkdir(parents=True)
        (current / "demo.txt").write_bytes(b"original")
        tool, = app.dispatch({"method":"tools/list"})["tools"]
        self.assertIn("session_key",tool["inputSchema"]["required"])
        self.assertNotIn(str(current), json.dumps(tool))
        alias = next(iter(app.MODELS))
        args = {"model":alias, "task":"file", "session_key":key}
        fake = FakeClient()
        with patch.object(app,"Client",return_value=fake):
            for _ in range(2):
                reply = app.dispatch({"method":"tools/call","params":{"name":tool["name"],"arguments":args}})
                result = json.loads(reply["content"][0]["text"])
                name, = result["presentation"]["files_in_current_outputs"]
                self.assertEqual((current / name).read_bytes(), b"hello")
                receipt = (self.output / result["job"] / "_receipt.json").read_text(encoding="utf8")
                self.assertEqual(json.loads(receipt)["files"][0]["preview_name"],name)
                self.assertNotIn(key,receipt)
                self.assertNotIn(str(current),receipt)
                self.assertTrue(result["released"])
        self.assertEqual((current / "demo.txt").read_bytes(), b"original")
        self.assertEqual(len(list(current.iterdir())),3)
        self.assertFalse(list(other.iterdir()))

    def test_configure_opt_in_session(self):
        key, current = self.enable_sessions()
        root = current.parents[3]
        command = [sys.executable, "-I", str(app.BASE / "configure.py"), "--session-root"]
        output = subprocess.check_output([*command, str(root)], timeout=10)
        server = json.loads(output)["mcpServers"]["openai-sandbox"]
        self.assertEqual(server["env"], {"OPENAI_SANDBOX_SESSION_ROOT":str(root)})
        invalid = subprocess.run([*command, str(current)], capture_output=True, timeout=10)
        self.assertNotEqual(invalid.returncode, 0)
        req = {"jsonrpc":"2.0","id":1,"method":"tools/list"}
        env = {k:v for k,v in os.environ.items() if not k.startswith("OPENAI_")}
        env.update(server["env"])
        reply = subprocess.check_output([server["command"],*server["args"]],env=env,
                                         input=(json.dumps(req)+"\n").encode(),timeout=10)
        self.assertIn("session_key", json.loads(reply)["result"]["tools"][0]["inputSchema"]["required"])
        self.assertNotIn(key, reply.decode("utf8"))

    def test_invalid_session_never_opens_container(self):
        key, current = self.enable_sessions()
        with patch.object(app,"Client") as client:
            for bad in ("../outputs", "a/b/c", key[:-1]+"a",str(current), None,key+"/..", key+" "):
                args={"model":next(iter(app.MODELS)),"task":"file","session_key":bad}
                result=app.dispatch({"method":"tools/call","params":{"name":app.TOOL["name"],"arguments":args}})
                self.assertTrue(result["isError"])
            args.update(session_key=key,task="leak "+key)
            res=app.dispatch({"method":"tools/call","params":{"name":app.TOOL["name"],"arguments":args}})
            self.assertTrue(res["isError"])
            client.assert_not_called()

    def test_preview_safe_types_and_integrity(self):
        key, current = self.enable_sessions()
        for name in ("demo.html", "demo.py", "demo.zip", "demo.csv"):
            result = FakeClient(filename=name).run("file")
            src=self.output / result["files"][0]["path"]
            if name.endswith(".csv"):
                src.write_bytes(b"changed")
            app.publish_files(result,key)
            expected="copy_failed" if name.endswith(".csv") else "archive_only"
            self.assertEqual(result["files"][0]["preview_status"],expected)
            self.assertTrue(src.exists())
            self.assertNotIn("presentation", result)
        self.assertFalse(list(current.iterdir()))

    def test_preview_recheck_on_session_disappearance(self):
        key, current = self.enable_sessions()
        result = FakeClient().run("file")
        current.rename(current.with_name("gone"))
        app.publish_files(result,key)
        self.assertEqual(result["files"][0]["preview_status"],"copy_failed")
        self.assertFalse(current.exists())
        self.assertTrue((self.output/result["files"][0]["path"]).exists())

    def test_bounded_download(self):
        client = app.Client.__new__(app.Client)
        class Response:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def iter_content(self, n): yield b"0123456789"
        class Session:
            def request(self, *args, **kwargs): return Response()
        client.session = Session()
        self.output.mkdir()
        with self.assertRaises(app.Failure):
            client.api("GET","/example",target=self.output / "test.part",remaining=9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
