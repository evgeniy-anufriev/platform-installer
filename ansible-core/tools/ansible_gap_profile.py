"""Opt-in per-interval counters for the linear applications play (Execution Node)."""
import functools
import gc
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
        self.vars_source = None
        self.gc_start = None
        self.gc_pause = 0
        self.values = {}
        self.wall = self.begin = time.monotonic_ns()
        self.cpu = self.initial_cpu = time.process_time_ns()

    def charge(self, key, elapsed):
        if self.vars_source == 'hostvars' and key.startswith('vars'):
            key = 'via_' + key
        self.values[key] = self.values.get(key, 0) + elapsed

    def switch(self, key):
        wall, cpu = time.monotonic_ns(), time.process_time_ns()
        elapsed = wall - self.wall
        if self.gc_pause:
            pause = min(self.gc_pause, elapsed)
            self.charge('vars_gc', pause)
            elapsed -= pause
            self.gc_pause = 0
        self.charge(self.current, elapsed)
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

    def collection(self, phase, info):
        # GC can interrupt the same method for seconds on a large project.
        # Subtract the pause from that method on the next clock transition.
        meter = self.meter
        if meter.vars_source and threading.get_ident() == meter.thread:
            if phase == 'start':
                meter.gc_start = time.monotonic_ns()
            elif meter.gc_start is not None:
                meter.gc_pause += time.monotonic_ns() - meter.gc_start
                meter.gc_start = None

    def patch(self, cls, method, key, inside_vars=False):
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
            if (inside_vars and not meter.vars_source) or meter.current == key or threading.get_ident() != meter.thread:
                return original(*args, **kwargs)
            previous, source = meter.current, meter.vars_source
            meter.switch('vars_task' if key == 'taskvars' and source else key)
            if key == 'vars':
                meter.vars_source = 'hostvars' if previous == 'hostvars' else 'direct'
            try:
                return original(*args, **kwargs)
            finally:
                meter.switch(previous)
                meter.vars_source = source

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
        from ansible.vars import manager
        from ansible.vars.hostvars import HostVars
        from ansible.inventory.group import Group
        from ansible.inventory.host import Host
        from ansible.playbook.play import Play
        from ansible.playbook.role import Role

        from execution_lifecycle import Journal

        for cls, method, key in (
            (PlayIterator, 'get_next_task_for_host', 'iterator'),
            (StrategyBase, '_process_pending_results', 'results'),
            (Journal, 'task_event', 'journal'), (Journal, 'event', 'journal'),
            (Journal, 'event_lock', 'lock'),
            (HostVars, 'raw_get', 'hostvars'),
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

        # Patch the references used by VariableManager itself, including the
        # imported module functions. Never inspect a variable, host or file name.
        for owner, method, key in (
            (VariableManager, '_get_magic_variables', 'vars_magic'),
            (manager, 'get_vars_from_inventory_sources', 'vars_inventory'),
            (manager, 'get_vars_from_path', 'vars_path'),
            (manager, 'get_group_vars', 'vars_groups'),
            (Group, 'get_vars', 'vars_groups'), (Host, 'get_vars', 'vars_host'),
            (manager, 'wrap_var', 'vars_facts'), (manager, 'clean_facts', 'vars_facts'),
            (manager, 'namespace_facts', 'vars_facts'),
            (Play, 'get_vars', 'vars_play'), (Play, 'get_vars_files', 'vars_play'),
            (Role, 'get_default_vars', 'vars_defaults'), (Role, 'get_vars', 'vars_role'),
            (Role, 'get_role_params', 'vars_params'), (Task, 'get_include_params', 'vars_params'),
            (Task, 'get_search_path', 'vars_search'),
            (manager, 'combine_vars', 'vars_merge'),
            (manager, 'warn_if_reserved', 'vars_reserved'),
        ):
            self.patch(owner, method, key, inside_vars=True)
        gc.callbacks.append(self.collection)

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
        if self.collection in gc.callbacks:
            gc.callbacks.remove(self.collection)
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
