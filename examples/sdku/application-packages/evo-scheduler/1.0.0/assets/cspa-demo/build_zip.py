"""Build the flat evo-scheduler IMPORT_METADATA archive from library placements."""
import csv
import io
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile


TYPE = "_tnCSPA_AlgDiag"
SOURCE_TOPIC = "cspa-main-topic"


class Dictionary:
    def __init__(self, path, columns, key):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            self.rows = list(csv.reader(stream, delimiter=";", strict=True))
        header = self.rows[0] if self.rows else []
        if not set(columns).issubset(header) or len(header) != len(set(header)):
            raise ValueError(f"{path.name}: invalid header")
        self.header = header
        self.key = key
        self.index = {}
        self.data = []
        separator = False
        for row in self.rows[1:]:
            if not any(row):
                row[:] = [""] * len(header)
                separator = True
            elif len(row) != len(header):
                raise ValueError(f"{path.name}: inconsistent column count")
            elif separator:
                self.data.append(row)
        if not separator:
            raise ValueError(f"{path.name}: missing empty row after header")

    def index_rows(self):
        for row in self.data:
            key = tuple(row[self.header.index(col)] for col in self.key)
            if key in self.index:
                raise ValueError("duplicate metadata key in source CSV")
            self.index[key] = row

    def add(self, **fields):
        key = tuple(fields[col] for col in self.key)
        if key in self.index:
            if any(self.index[key][self.header.index(col)] != value for col, value in fields.items()):
                raise ValueError("generated metadata conflicts with source CSV")
            return
        row = [fields.get(col, "") for col in self.header]
        self.rows.append(row)
        self.index[key] = row

    def replace_topic(self, column, topic):
        index = self.header.index(column)
        for row in self.data:
            if row[index] == SOURCE_TOPIC:
                row[index] = topic

    def encode(self):
        stream = io.StringIO(newline="")
        csv.writer(stream, delimiter=";").writerows(self.rows)
        return stream.getvalue().encode("utf-8")


def build(source, output, context):
    files = {}
    for path in sorted(source.iterdir()):
        if path.is_dir():
            raise ValueError("CSV files must be at the root of the source directory")
        if path.suffix.lower() == ".csv":
            key = path.stem.lower()
            if key in files:
                raise ValueError("duplicate dictionary filename")
            files[key] = path
    objects = Dictionary(files["objects"], ("parent", "name", "label", "type"), ("name",))
    routes = Dictionary(files["routeattrs"], ("object", "parameter", "descentRule", "topic"),
                        ("object", "parameter"))
    topics = Dictionary(files["topics"], ("name", "properties"), ("name",))
    topic = context["topic"]
    if not isinstance(topic, str) or not topic or not context["slots"]:
        raise ValueError("missing main topic or application placements")
    routes.replace_topic("topic", topic)
    topics.replace_topic("name", topic)
    for table in (objects, routes, topics):
        table.index_rows()
    if (topic,) not in topics.index:
        topics.add(name=topic, properties='""')
    names = set()
    for app in context["slots"]:
        for host in sorted(app["hosts"]):
            container = app["instance"] + "-" + host
            name = TYPE + "_" + container.replace("-", "_")
            if name in names:
                raise ValueError("container names collide after CSV normalization")
            names.add(name)
            label = TYPE + "_" + (app["slot"] + "-" + host).replace("-", "_")
            objects.add(parent="", name=name, label=label, type=TYPE)
            route = dict(object=name, parameter=".", descentRule="rcv", topic=topic)
            if "active" in routes.header:
                route["active"] = "true"
            routes.add(**route)
    if not names:
        raise ValueError("no placed containers")
    generated = {"objects": objects, "routeattrs": routes, "topics": topics}
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        for key, path in files.items():
            if key in generated:
                archive.writestr(path.name, generated[key].encode())
            else:
                archive.write(path, path.name)


if __name__ == "__main__":
    try:
        build(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3]))
    except (KeyError, TypeError, ValueError, OSError, csv.Error) as error:
        sys.exit(f"CSPA_DEMO_CSV_INVALID: {error}")
