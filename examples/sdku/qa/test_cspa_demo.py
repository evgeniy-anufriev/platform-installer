"""Exercise the package hook with real curl and an in-process scheduler double."""
import csv
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from zipfile import ZipFile

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar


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

    def do_POST(self):
        self.server.events.append(("POST", self.path))
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        envelope = ("Content-Type: " + self.headers["Content-Type"] + "\r\n\r\n").encode()
        for part in BytesParser(policy=policy.default).parsebytes(envelope + payload).iter_parts():
            self.server.parts[part.get_param("name", header="content-disposition")] = (
                part.get_filename(), part.get_content_type(), part.get_payload(decode=True))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"37")

    def do_GET(self):
        self.server.events.append(("GET", self.path))
        self.send_response(200)
        self.end_headers()
        state = self.server.states.pop(0)
        self.wfile.write(json.dumps({"id": 37, "status": state}).encode())


class CspaDemo(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "config/cspa-demo/csv"
        shutil.copytree(APP / "assets/cspa-demo", self.source.parent)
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

    def context(self, enabled=True):
        slots = {
            "scheduler-main": {"instanceId": "scheduler-main-cspa", "placements": {"app1": {}}},
            "alarm-service": {"instanceId": "alarm-service-cspa", "placements": {"app2": {}, "app1": {}}},
        }
        defaults = yaml.safe_load((LIB / "roles/library_cspa/defaults/main.yml").read_text())
        overrides = defaults["platform_library_definition"]["slots"]["evo-scheduler"]["overrides"]["parameters"]
        app_defaults = yaml.safe_load((APP / "roles/application_evo-scheduler/defaults/main.yml").read_text())
        parameters = app_defaults["platform_application_definition"]["defaults"]["parameters"]
        variables = dict(application_job={"application": {"scripts": [{"id": "import-metadata"}] if enabled else []}},
                         application_parameters=overrides,
                         application_topics={"kafka": {"main": {"name": "site-main"}}},
                         application_topology={"cspa": slots, "another-library": {"unused": {}}},
                         library_instance_id="cspa")
        value = Templar(loader=DataLoader(), variables=variables).template(parameters["CSPA_DEMO_CONTEXT"])
        return json.loads(value) if isinstance(value, str) else value

    def invoke(self, source, context):
        manifest = json.loads((APP / "application.yml").read_text())
        action = json.loads((LIB / "library.yml").read_text())["user_scenarios"]["demo_project"]["action"]
        script = next(s for s in manifest["scripts"] if s["id"] == action["script_ref"])
        self.assertEqual((script["phase"], script["execution"]), ("after_ready", "once"))
        params = dict(METADATA_SCHEDULER_URL="http://127.0.0.1:%d" % self.server.server_port,
                      METADATA_IMPORT_FILE=str(source), CSPA_DEMO_CONTEXT=json.dumps(context))
        argv = [params[a["name"]] for a in script["argv"]]
        return subprocess.run(["sh", str(APP / script["source"]), *argv], cwd=self.root,
                              capture_output=True, text=True, timeout=18)

    def test_csv_and_http(self):
        with (self.source / "objects.csv").open("a") as f:
            f.write(';static;"Насос; №1";Other\n')
        with (self.source / "routeAttrs.csv").open("w") as f:
            f.write("object;parameter;active;descentRule;topic\n;;;;\n")
            f.write("static;.;true;rcv;cspa-main-topic\nother;.;true;rcv;independent\n")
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
                self.assertEqual(set(archive.namelist()), set(before))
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
                self.assertEqual([r["topic"] for r in routes], ["site-main", "independent"] + ["site-main"] * 3)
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

    def test_bad_input_and_unready_endpoint(self):
        context = self.context()
        context["slots"].append(context["slots"][0])
        self.assertNotEqual(self.invoke(self.source, context).returncode, 0)
        self.assertEqual(self.server.events, [])
        self.server.allow = "OPTIONS, GET"
        self.assertNotEqual(self.invoke(self.source, self.context()).returncode, 0)
        self.assertEqual(self.server.events, [("OPTIONS", UPLOAD)])

    def test_existing_sdku_file(self):
        self.assertEqual(self.context(False), {})
        path = self.root / "demo_sdku.xlsx"
        path.write_bytes(b"xlsx-fixture")
        result = self.invoke(path, {})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.parts["file"][2], path.read_bytes())
        self.assertEqual(self.server.events, [("OPTIONS", UPLOAD), ("POST", UPLOAD)])


if __name__ == "__main__":
    unittest.main()
