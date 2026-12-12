"""Opt-in per-interval counters for the linear applications play (Execution Node)."""
import functools
import json
import os
import re
import stat
import threading
import time

FLAG = 'profile-ansible.enabled'
OUTPUT = 'ansible-gaps.jsonl'
LIMIT = 32 * 1024 * 1024
UUID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')


def enabled(root):
    try:
        info = os.lstat(os.path.join(root, FLAG))
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == 0
                and 0 <= time.time() - info.st_mtime < 6 * 3600)
    except OSError:
        return False


class Meter:
    """Charge each interval to the innermost active operation exactly once."""
    def __init__(self):
        self.thread = threading.get_ident()
        self.current = 'other'
        self.values = {}
        self.wall = self.begin = time.monotonic_ns()
        self.cpu = self.initial_cpu = time.process_time_ns()

    def switch(self, key):
        wall, cpu = time.monotonic_ns(), time.process_time_ns()
        self.values[self.current] = self.values.get(self.current, 0) + wall - self.wall
        self.wall, self.cpu, self.current = wall, cpu, key

    def take(self):
        self.switch(self.current)
        result = self.begin, self.wall, self.cpu - self.initial_cpu, self.values
        self.begin, self.initial_cpu, self.values = self.wall, self.cpu, {}
        return result


class GapProfile:
    def __init__(self, directory):
        self.originals = []
        self.meter = Meter()
        self.fd = os.open(os.path.join(directory, OUTPUT),
                          os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        self.writable = True

    def record(self, kind, task_id):
        # No args, hostnames, template text, result data or exception text.
        try:
            if not self.writable:
                return
            if os.fstat(self.fd).st_size >= LIMIT - 4096:
                self.writable = False
                return
            ident = str(task_id)
            row = [kind, ident if UUID.fullmatch(ident) else '', *self.meter.take()]
            data = (json.dumps(row, separators=(',', ':')) + '\n').encode('ascii')
            if os.write(self.fd, data) != len(data):
                self.writable = False
        except Exception:
            self.writable = False

    def patch(self, cls, method, key):
        descriptor = vars(cls).get(method)
        if descriptor is None:
            return
        if not isinstance(descriptor, staticmethod) and not callable(descriptor):
            return
        original = getattr(cls, method)

        @functools.wraps(original)
        def measured(*args, **kwargs):
            meter = self.meter
            # Avoid clock calls for every recursive template item. Ansible
            # background threads are outside the controller's linear timeline.
            if meter.current == key or threading.get_ident() != meter.thread:
                return original(*args, **kwargs)
            previous = meter.current
            meter.switch(key)
            try:
                return original(*args, **kwargs)
            finally:
                meter.switch(previous)

        self.originals.append((cls, method, descriptor))
        setattr(cls, method, staticmethod(measured) if isinstance(descriptor, staticmethod) else measured)

    def install(self):
        from ansible.executor.play_iterator import PlayIterator
        from ansible.executor.task_executor import TaskExecutor
        from ansible.executor.task_queue_manager import TaskQueueManager
        from ansible.parsing.dataloader import DataLoader
        from ansible.playbook.included_file import IncludedFile
        from ansible.playbook.role_include import IncludeRole
        from ansible.playbook.task import Task
        from ansible.plugins.strategy import StrategyBase
        from ansible.template import Templar
        from ansible.vars.manager import VariableManager

        from execution_lifecycle import Journal

        for cls, method, key in (
            (PlayIterator, 'get_next_task_for_host', 'iterator'),
            (StrategyBase, '_process_pending_results', 'results'),
            (Journal, 'task_event', 'journal'), (Journal, 'event', 'journal'),
            (Journal, 'event_lock', 'lock'),
            (VariableManager, 'get_vars', 'vars'), (Task, 'get_vars', 'taskvars'),
            (Templar, 'template', 'jinja'), (IncludeRole, 'get_block_list', 'role'),
            (IncludedFile, 'process_include_results', 'include'),
            (StrategyBase, '_load_included_file', 'tasks'),
            (StrategyBase, '_queue_task', 'queue'),
            (StrategyBase, '_wait_on_pending_results', 'wait'),
            (TaskQueueManager, 'send_callback', 'callback'),
            (DataLoader, 'load_from_file', 'yaml'),
        ):
            self.patch(cls, method, key)

        run = TaskExecutor.run

        @functools.wraps(run)
        def measured_run(executor, *args, **kwargs):
            # Workers inherit a copy of the controller meter on fork.
            previous = self.meter
            self.meter = Meter()
            try:
                return run(executor, *args, **kwargs)
            finally:
                self.record('worker', getattr(getattr(executor, '_task', None), '_uuid', ''))
                self.meter = previous

        self.originals.append((TaskExecutor, 'run', run))
        TaskExecutor.run = measured_run

    def close(self):
        for cls, method, original in reversed(self.originals):
            setattr(cls, method, original)
        self.originals.clear()
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


def start(journal):
    if not enabled(journal.root):
        return None
    profile = GapProfile(journal.directory)
    try:
        profile.install()
        return profile
    except Exception:
        profile.close()
        return None
