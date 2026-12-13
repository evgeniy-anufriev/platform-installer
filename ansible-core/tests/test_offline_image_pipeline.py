"""Exercise the actual library delivery tasks with two local inventory hosts."""
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import unittest

import yaml


CORE = Path(__file__).resolve().parents[1]

# The first load cannot finish until the other host has started loading and
# the next TAR is present. A second simultaneous load on this host fails mkdir.
DOCKER = """#!/bin/sh
set -eu
case "$1" in
  image) echo '[]'; exit 1 ;;
  tag) echo tag >> "$NODE/log" ;;
  load)
    mkdir "$NODE/loading"
    [ "$(find "$NODE" -maxdepth 1 -name '.application-image-*' | wc -l)" -eq 1 ]
    n=$(cat "$3")
    echo "$(dirname "$3")" >> "$NODE/directories"
    echo "start $n" >> "$NODE/log"
    if [ "$n" = 1 ]; then
      touch "$NODE/started"
      tries=0
      while [ ! -e "$OTHER/started" ] || [ "$(find "$NODE" -name 'image-*.tar' | wc -l)" -lt 2 ]; do
        tries=$((tries+1))
        [ "$tries" -lt 200 ] || exit 8
        sleep .1
      done
      [ "$(find "$NODE" -name 'image-*.tar' | wc -l)" -eq 2 ]
    fi
    rmdir "$NODE/loading"
    echo "end $n" >> "$NODE/log"
    if [ "$FAIL" = yes ] && [ "$n" = 1 ]; then exit 9; fi ;;
  *) exit 2 ;;
esac
"""


class OfflinePipelineTests(unittest.TestCase):
    def run_delivery(self, fail=False, wrong_size=False):
        source = yaml.safe_load((CORE / "playbooks/applications/tasks/ordered-library.yml").read_text())
        first = next(i for i, t in enumerate(source) if t.get("register") == "application_library_image_inventory")
        last = next(i for i, t in enumerate(source)
                    if t.get("ansible.builtin.include_role", {}).get("tasks_from") == "image_delivery_library")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            docker = root / "docker"
            docker.write_text(DOCKER)
            docker.chmod(0o700)
            hosts = {}
            for name, other in (("left", "right"), ("right", "left")):
                node = root / name
                node.mkdir()
                env = dict(PATH=folder + ":" + os.environ["PATH"], NODE=str(node), OTHER=str(root / other),
                           FAIL="yes" if fail else "no")
                jobs = []
                for n in range(1, 4):
                    archive = node / f"{n}.tar"
                    archive.write_text(str(n))
                    requirement = dict(imageId=f"sha256:{n}", platform=dict(os="linux", architecture="amd64"))
                    size = 2 if wrong_size and n == 2 else 1
                    jobs.append(dict(hostId=name, account=pwd.getpwuid(os.getuid()).pw_name,
                                     source=dict(source="OFFLINE_BUNDLE"), settings=dict(image=f"qa:{n}"),
                                     authority=dict(requirement=requirement, offlineBundle=dict(size=size)),
                                     dockerEnvironment=env, archivePath=str(archive)))
                hosts[name] = dict(application_library_runtime_jobs=jobs, platform_application_image_tmp_dir=str(node),
                                   platform_application_image_load_timeout=40)
            (root / "inv.yml").write_text(yaml.safe_dump(dict(all=dict(hosts=hosts))))
            play = dict(hosts="all", connection="local", gather_facts=False, any_errors_fatal=True,
                        strategy="linear", tasks=source[first:last + 1])
            (root / "play.yml").write_text(yaml.safe_dump([play], sort_keys=False))
            result = subprocess.run(["ansible-playbook", "-f", "2", "-i", "inv.yml", "play.yml"], cwd=root,
                                    env=dict(os.environ, ANSIBLE_COLLECTIONS_PATH=str(CORE / "collections")),
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(2 if fail or wrong_size else 0, result.returncode, result.stdout + result.stderr)
            expected = ["start 1", "end 1"]
            if not fail and not wrong_size:
                expected += ["start 2", "end 2", "start 3", "end 3", "tag", "tag", "tag"]
            for name in hosts:
                self.assertEqual(expected, (root / name / "log").read_text().splitlines())
                self.assertEqual(1, len(set((root / name / "directories").read_text().splitlines())))
                self.assertEqual([], list((root / name).glob(".application-image-*")))

    def test_nodes_overlap_with_one_pending_tar_per_node(self):
        self.run_delivery(False)

    def test_failed_load_stops_queue_and_cleans_both_archives(self):
        self.run_delivery(True)

    def test_prefetched_archive_is_size_checked_before_load(self):
        self.run_delivery(wrong_size=True)
