"""Build the flat evo-scheduler IMPORT_METADATA archive from library placements."""
import csv
import io
import json
from pathlib import Path
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile


class Dictionary:
    def __init__(self, path, columns, key, route_topic=None):
        self.original = path.read_bytes()
        source = self.original.decode("utf-8")
        stream = io.StringIO(source, newline="")
        first_line = stream.readline()
        self.eol = next((eol for eol in ("\r\n", "\r", "\n") if first_line.endswith(eol)), "\n")
        stream.seek(1 if source.startswith("\ufeff") else 0)
        reader = csv.reader(stream, delimiter=";", strict=True)
        header = next(reader, [])
        if not set(columns).issubset(header) or len(header) != len(set(header)):
            raise ValueError(f"{path.name}: invalid header")
        self.header = header
        self.key = key
        self.keys = set()
        self.additions = io.StringIO(newline="")
        self.writer = csv.writer(self.additions, delimiter=";", lineterminator=self.eol)
        if route_topic is not None:
            topic_column = header.index("topic")
            # Locate the raw cell in each validated record so quoting, newlines and
            # other columns survive an update, including in multiline records.
            field = r'(?:"(?:[^"]|"")*"|[^;\r\n]*)'
            topic_cell = re.compile(rf'(?:{field};){{{topic_column}}}({field})(?=;|[\r\n]|$)')
        edits = []
        copied = 0
        row_start = stream.tell()
        separator = False
        for row in reader:
            if not any(row):
                separator = True
            elif len(row) != len(header):
                raise ValueError(f"{path.name}: inconsistent column count")
            elif separator:
                self.keys.add(tuple(row[header.index(col)] for col in key))
                if route_topic is not None and row[topic_column] != route_topic:
                    match = topic_cell.match(source, row_start, stream.tell())
                    if match is None:
                        raise ValueError(f"{path.name}: cannot locate topic column at line {reader.line_num}")
                    start, end = match.span(1)
                    value = route_topic
                    if source.startswith('"', start) or any(c in value for c in ';"\r\n'):
                        value = '"' + value.replace('"', '""') + '"'
                    edits.extend((source[copied:start], value))
                    copied = end
            row_start = stream.tell()
        if not separator:
            raise ValueError(f"{path.name}: missing empty row after header")
        if edits:
            edits.append(source[copied:])
            self.original = "".join(edits).encode("utf-8")

    def add(self, **fields):
        key = tuple(fields[col] for col in self.key)
        if key in self.keys:
            return
        self.writer.writerow([fields.get(col, "") for col in self.header])
        self.keys.add(key)

    def encode(self):
        extra = self.additions.getvalue()
        if extra and not self.original.endswith((b"\n", b"\r")):
            extra = self.eol + extra
        return self.original + extra.encode("utf-8")


def diagnostic_rows(slots, rules):
    if not isinstance(rules, list) or not rules:
        raise ValueError("expected a nonempty list of diagnostic rules")
    names = set()
    for rule in rules:
        if not isinstance(rule, dict) or not all(isinstance(rule.get(k), str) and rule[k].strip()
                                                for k in ("type", "prefix")):
            raise ValueError("each diagnostic rule requires a type and a prefix")
        if rule.keys() - {"type", "prefix", "slots"}:
            raise ValueError("unknown diagnostic rule field")
        selected = rule.get("slots")
        if selected is not None and (not isinstance(selected, list) or not selected or
                                     not all(isinstance(slot, str) and slot for slot in selected)):
            raise ValueError("slots must be a nonempty list of slot IDs")
        for app in slots:
            if selected is not None and app["slot"] not in selected:
                continue
            for host in sorted(app["hosts"]):
                name = rule["prefix"] + (app["instance"] + "-" + host).replace("-", "_")
                if name in names:
                    raise ValueError("diagnostic rules generate the same object name")
                names.add(name)
                label = rule["prefix"] + (app["slot"] + "-" + host).replace("-", "_")
                yield name, label, rule["type"]


def build(source, output, topic, slots):
    files = {}
    for path in sorted(source.iterdir()):
        if path.is_dir():
            raise ValueError("CSV files must be at the root of the source directory")
        if path.suffix.lower() == ".csv":
            key = path.stem.lower()
            if key in files:
                raise ValueError("duplicate dictionary filename")
            files[key] = path
    if not isinstance(topic, str) or not topic or not slots:
        raise ValueError("missing main topic or application placements")
    objects = Dictionary(files["objects"], ("parent", "name", "label", "type"), ("name",))
    routes = Dictionary(files["routeattrs"], ("object", "parameter", "descentRule", "topic"),
                        ("object", "parameter"), route_topic=topic)
    topics = Dictionary(files["topics"], ("name", "properties"), ("name",))
    rules = json.loads((source / "types.json").read_text(encoding="utf-8-sig"))
    topics.add(name=topic, properties='""')
    for name, label, object_type in diagnostic_rows(slots, rules):
        objects.add(parent="", name=name, label=label, type=object_type)
        route = dict(object=name, parameter=".", descentRule="rcv", topic=topic)
        if "active" in routes.header:
            route["active"] = "true"
        routes.add(**route)
    generated = {"objects": objects, "routeattrs": routes, "topics": topics}
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        for key, path in files.items():
            if key in generated:
                archive.writestr(path.name, generated[key].encode())
            else:
                archive.write(path, path.name)


if __name__ == "__main__":
    try:
        build(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")))
    except (KeyError, TypeError, ValueError, OSError, csv.Error) as error:
        sys.exit(f"CSPA_DEMO_CSV_INVALID: {error}")
