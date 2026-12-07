"""Exercise the package hook with real curl and an in-process scheduler double."""
import csv
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from zipfile import ZipFile



ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "application-packages/evo-scheduler/1.0.0"
LIB = ROOT / "library-packages/cspa/1.0.0"
UPLOAD = "/task/with-upload/IMPORT_METADATA"


class Scheduler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_OPTIONS(self):
        self.server.events.append(("OPTIONS", self.path))
        self.send_response(200)
        self.send_header("Allow", self.server.allow)
        self.end_headers()

    def receive_parts(self):
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        envelope = ("Content-Type: " + self.headers["Content-Type"] + "\r\n\r\n").encode()
        for part in BytesParser(policy=policy.default).parsebytes(envelope + payload).iter_parts():
            self.server.parts[part.get_param("name", header="content-disposition")] = (
                part.get_filename(), part.get_content_type(), part.get_payload(decode=True))

    def do_POST(self):
        self.server.events.append(("POST", self.path))
        self.receive_parts()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"37")

    def do_GET(self):
        self.server.events.append(("GET", self.path))
        self.send_response(200)
        self.end_headers()
        state = self.server.states.pop(0)
        self.wfile.write(json.dumps({"id": 37, "status": state}).encode())


class Impexp(Scheduler):
    def upload(self):
        self.server.parts.clear()
        self.receive_parts()
        self.server.events.append((self.command, self.path, self.server.parts.copy()))
        self.send_response(self.server.codes.pop(0))
        self.end_headers()

    do_POST = do_PUT = upload


class CspaDemo(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "inputs"
        shutil.copytree(LIB / "assets/cspa-demo", self.source)
        self.server = HTTPServer(("127.0.0.1", 0), Scheduler)
        self.server.allow = "OPTIONS, POST"
        self.server.events = []
        self.server.states = ["COMPLETED"]
        self.server.parts = {}
        self.addCleanup(self.server.server_close)
        t = threading.Thread(target=self.server.serve_forever)
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.server.shutdown)

    def context(self):
        return {"topic": "site-main", "slots": [
            {"slot": "alarm-service", "instance": "alarm-service-cspa", "hosts": ["app2", "app1"]},
            {"slot": "scheduler-main", "instance": "scheduler-main-cspa", "hosts": ["app1"]}]}

    def invoke(self, source, context):
        base = "http://127.0.0.1:%d" % self.server.server_port
        if context:
            action = json.loads((LIB / "library.yml").read_text())["user_scenarios"]["demo_project"]["actions"][0]
            placements = self.root / "placements.json"
            placements.write_text(json.dumps(context["slots"]))
            command = [LIB / action["source"], base, context["topic"], placements]
        else:
            script = json.loads((APP / "application.yml").read_text())["scripts"][0]
            command = [APP / script["source"], base, source]
        return subprocess.run(["sh", *command], cwd=self.root, env=dict(os.environ, PLATFORM_SCRIPT_ASSETS=str(source)),
                              capture_output=True, text=True, timeout=18)

    def test_csv_and_http(self):
        with (self.source / "objects.csv").open("a") as f:
            f.write(';static;"Насос; №1";Other\n')
        with (self.source / "routeAttrs.csv").open("w") as f:
            f.write("object;parameter;active;descentRule;topic\n;;;;\n")
            f.write("static;.;true;rcv;cspa-main-topic\nother;.;true;rcv;\n")
        extra = b"name;label\r\n;\r\n"
        (self.source / "objectTypes.csv").write_bytes(extra)
        before = {p.name: p.read_bytes() for p in self.source.iterdir()}
        self.server.states = ["STARTED", "COMPLETED", "COMPLETED"]
        for _ in range(2):
            result = self.invoke(self.source, self.context())
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"changed": True, "status": "ok"})
            name, _, content = self.server.parts["file"]
            self.assertEqual(name, "cspa-demo.zip")
            self.assertEqual(self.server.parts["request"][1:], ("application/json", b'{"project":"default_project"}'))
            with ZipFile(io.BytesIO(content)) as archive:
                self.assertEqual(set(archive.namelist()), {name for name in before if name.endswith(".csv")})
                self.assertEqual(archive.read("objectTypes.csv"), extra)
                def rows(filename):
                    data = io.StringIO(archive.read(filename).decode(), newline="")
                    return [row for row in csv.DictReader(data, delimiter=";") if any(row.values())]
                objects, routes = rows("objects.csv"), rows("routeAttrs.csv")
                self.assertEqual(objects[0]["label"], "Насос; №1")
                names = ["_tnCSPA_AlgDiag_" + suffix for suffix in
                         ("alarm_service_cspa_app1", "alarm_service_cspa_app2", "scheduler_main_cspa_app1")]
                self.assertEqual([o["name"] for o in objects[1:]], names)
                self.assertEqual(objects[1]["label"], "_tnCSPA_AlgDiag_alarm_service_app1")
                self.assertTrue(all(o["type"] == "_tnCSPA_AlgDiag" and o["parent"] == "" for o in objects[1:]))
                self.assertEqual([r["object"] for r in routes[2:]], names)
                self.assertTrue(all(r["active"] == "true" and r["parameter"] == "." and
                                    r["descentRule"] == "rcv" for r in routes[2:]))
                self.assertEqual([r["topic"] for r in routes], ["site-main"] * 5)
                self.assertEqual(rows("topics.csv"), [{"name": "site-main", "properties": '""'}])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.source.iterdir()})
        self.assertEqual(self.server.events, [("OPTIONS", UPLOAD), ("POST", UPLOAD), ("GET", "/info/37"),
                                              ("GET", "/info/37"), ("OPTIONS", UPLOAD), ("POST", UPLOAD),
                                              ("GET", "/info/37")])

    def test_failed_job(self):
        self.server.states = ["FAILED"]
        result = self.invoke(self.source, self.context())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("JOB_UNSUCCESSFUL", result.stderr)

    def invoke_impexp(self, codes):
        self.server.RequestHandlerClass = Impexp
        self.server.codes = list(codes)
        self.server.events.clear()
        url = "http://127.0.0.1:%d" % self.server.server_port
        return subprocess.run(["sh", LIB / "assets/scripts/import-cspa-impexp.sh", url],
                              env=dict(os.environ, PLATFORM_SCRIPT_ASSETS=str(self.source)),
                              cwd=self.root, capture_output=True, text=True, timeout=10)

    def test_impexp_sends_same_workbook_twice_in_order(self):
        workbook = (LIB / "assets/impexp/demo_cspa_meta.xlsx").read_bytes()
        (self.source / "demo_cspa_meta.xlsx").write_bytes(workbook)
        result = self.invoke_impexp([201, 204])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"changed": True, "status": "ok"})
        self.assertEqual([(m, p) for m, p, _ in self.server.events],
                         [("POST", "/cspa-config"), ("PUT", "/tag-value/file")])
        for _, _, parts in self.server.events:
            self.assertEqual(set(parts), {"file"})
            self.assertEqual(parts["file"][0], "demo_cspa_meta.xlsx")
            self.assertEqual(parts["file"][2], workbook)

    def test_impexp_missing_asset_and_http_errors(self):
        self.assertNotEqual(self.invoke_impexp([]).returncode, 0)
        self.assertEqual(self.server.events, [])
        (self.source / "demo_cspa_meta.xlsx").write_bytes(b"fixture")
        for codes, paths in [([503], ["/cspa-config"]), ([200, 422], ["/cspa-config", "/tag-value/file"])]:
            result = self.invoke_impexp(codes)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("HTTP %d" % codes[-1], result.stderr)
            self.assertEqual([p for _, p, _ in self.server.events], paths)

    def test_two_types_update_existing_route_and_append_missing_rows(self):
        (self.source / "types.json").write_text(json.dumps([
            {"type": "Algorithm", "prefix": "_alg_"},
            {"type": "Scheduler", "prefix": "_sch_", "slots": ["scheduler-main"]},
        ]))
        name = "_alg_alarm_service_cspa_app1"
        objects = ('\ufeffparent;name;label;type\r\n;;;\r\nroot;' + name +
                   ';"Пользовательская; подпись";Existing').encode()
        routes = ("object;parameter;active;descentRule;topic\n;;;;\n" +
                  name + ";.;false;rcv;cspa-main-topic").encode()
        topics = b'name;properties\r\n;\r\nsite-main;"custom settings"'
        before = {"objects.csv": objects, "routeAttrs.csv": routes, "topics.csv": topics}
        for filename, raw in before.items():
            (self.source / filename).write_bytes(raw)
        result = self.invoke(self.source, self.context())
        self.assertEqual(result.returncode, 0, result.stderr)
        with ZipFile(io.BytesIO(self.server.parts["file"][2])) as archive:
            for filename, raw in before.items():
                self.assertEqual((self.source / filename).read_bytes(), raw)
                if filename != "routeAttrs.csv":
                    self.assertTrue(archive.read(filename).startswith(raw))
            self.assertEqual(archive.read("topics.csv"), topics)
            added = archive.read("objects.csv")[len(objects):].decode()
            self.assertEqual(added.splitlines(), ["",
                ";_alg_alarm_service_cspa_app2;_alg_alarm_service_app2;Algorithm",
                ";_alg_scheduler_main_cspa_app1;_alg_scheduler_main_app1;Algorithm",
                ";_sch_scheduler_main_cspa_app1;_sch_scheduler_main_app1;Scheduler"])
            updated_route = routes.replace(b"cspa-main-topic", b"site-main")
            self.assertTrue(archive.read("routeAttrs.csv").startswith(updated_route + b"\n"))
            appended_routes = archive.read("routeAttrs.csv")[len(updated_route):].decode()
            self.assertEqual(appended_routes.count("site-main"), 3)
            self.assertNotIn(name, appended_routes)

    def test_update_only_topic_cells_and_reuse_generated_csv(self):
        header = '\ufeffobject;topic;parameter;descentRule;custom\r\n'
        preamble = 'object;topic;parameter;descentRule;custom\r\n;;;;\r\n'
        source_rows = ('"насос; ""А""\r\nБ";"old";.;rcv;"свой; текст"\r\n'
                       'fixed;site-main;.;rcv;"old"\r\n'
                       'fixed;;"other";send;old')
        route_file = self.source / "routeAttrs.csv"
        route_file.write_bytes((header + preamble + source_rows).encode())
        expected = source_rows.replace(';"old";.;', ';"site-main";.;').replace('fixed;;', 'fixed;site-main;')
        first_output = None
        for _ in range(2):
            result = self.invoke(self.source, self.context())
            self.assertEqual(result.returncode, 0, result.stderr)
            with ZipFile(io.BytesIO(self.server.parts["file"][2])) as archive:
                output = {p: archive.read(p) for p in archive.namelist()}
            self.assertTrue(output["routeAttrs.csv"].startswith((header + preamble + expected + '\r\n').encode()))
            if first_output is not None:
                self.assertEqual(output, first_output)
            first_output = output
            for filename, data in output.items():
                (self.source / filename).write_bytes(data)
            self.server.states = ["COMPLETED"]

    def test_bad_input_and_unready_endpoint(self):
        context = self.context()
        context["slots"].append(context["slots"][0])
        self.assertNotEqual(self.invoke(self.source, context).returncode, 0)
        self.assertEqual(self.server.events, [])
        self.server.allow = "OPTIONS, GET"
        self.assertNotEqual(self.invoke(self.source, self.context()).returncode, 0)
        self.assertEqual(self.server.events, [("OPTIONS", UPLOAD)])

    def test_existing_sdku_file(self):
        path = self.root / "demo_sdku.xlsx"
        path.write_bytes(b"xlsx-fixture")
        result = self.invoke(path, {})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.parts["file"][2], path.read_bytes())
        self.assertEqual(self.server.events, [("OPTIONS", UPLOAD), ("POST", UPLOAD)])


if __name__ == "__main__":
    unittest.main()
