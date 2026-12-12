from __future__ import absolute_import, division, print_function

import os
import re
import sys
import time

from ansible.plugins.callback import CallbackBase
from ansible.template import Templar


DOCUMENTATION = r"""
name: execution_events_json
type: aggregate
short_description: Emit safe Ansible task progress into an owned execution journal
version_added: "1.0.0"
description:
  - Emits bounded task lifecycle details into the authoritative Execution Node journal.
  - Includes original module results unless protected by no_log or censored.
  - The callback is disabled unless explicitly enabled by the trusted execution controller.
requirements:
  - A controller-owned active Platform Installer execution journal.
"""


_CORE_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "..", ".."))
_TOOLS_ROOT = os.path.join(_CORE_ROOT, "tools")
if _TOOLS_ROOT not in sys.path:
    sys.path.insert(0, _TOOLS_ROOT)

from execution_lifecycle import EXECUTION_STATE_ROOT, Journal  # noqa: E402


SAFE_ROLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,255}$")


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "platform.core.execution_events_json"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super(CallbackModule, self).__init__()
        self._starts = {}
        self._library_action = None
        self._timings = None
        self._gap_profile = None

    def v2_playbook_on_start(self, playbook):
        if self._run_id() and os.environ.get('PLATFORM_EXECUTION_ACTION_ID') == 'applications:apply':
            try:
                from ansible_gap_profile import start
                self._gap_profile = start(self._journal())
            except Exception:
                # Optional profiling must never block the installation or journal.
                self._gap_profile = None

    def _context(self, task=None):
        context = {
            "phaseId": os.environ.get("PLATFORM_EXECUTION_PHASE_ID", ""),
            "actionId": os.environ.get("PLATFORM_EXECUTION_ACTION_ID", ""),
            "serviceDeployment": os.environ.get("PLATFORM_EXECUTION_SERVICE_DEPLOYMENT", ""),
        }
        if task is not None and not context['serviceDeployment'] and context['actionId'].startswith('applications:'):
            try:
                variables = task.get_vars()
                templar = Templar(loader=getattr(self, '_loader', None), variables=variables)
                # Resolve only public identity selectors, never task arguments,
                # environment or result payload (including no_log results).
                for expression in ('application_runtime_job.instanceId', 'application_instance_id', 'application_library_id'):
                    try:
                        value = templar.template('{{ ' + expression + " | default('') }}")
                    except Exception:
                        continue
                    if isinstance(value, str) and SAFE_ROLE.fullmatch(value):
                        context['serviceDeployment'] = value
                        break
            except Exception:
                pass
        return context

    def _run_id(self):
        return os.environ.get("PLATFORM_EXECUTION_RUN_ID", "")

    def _journal(self):
        return Journal(os.environ.get("PLATFORM_EXECUTION_STATE_ROOT", EXECUTION_STATE_ROOT), self._run_id())

    def _uuid(self, task):
        value = getattr(task, "_uuid", "")
        return str(value) if value is not None else ""

    def _role(self, task):
        role = getattr(task, "_role", None)
        try:
            value = role.get_name() if role is not None else ""
        except Exception:
            return ""
        return value if isinstance(value, str) and SAFE_ROLE.match(value) else ""

    def _name(self, task, no_log):
        if no_log:
            # Task labels are useful progress metadata, but a templated label
            # could interpolate secret material. Use only a static source
            # label for no_log tasks; show template expressions literally.
            # Result tasks may already have a rendered name. The original
            # data source retains the expression without its substituted value.
            source = task.get_ds()
            value = source.get("name") if isinstance(source, dict) else None
            if not isinstance(value, str):
                return "Скрытая задача"
            return value
        try:
            value = getattr(task, "name", "")
        except Exception:
            return ""
        return value if isinstance(value, str) and not any(marker in value for marker in ("{{", "{%", "{#")) else "Ansible task"

    def _no_log(self, task, result=None):
        if bool(getattr(task, "no_log", False)):
            return True
        payload = getattr(result, "_result", {}) if result is not None else {}
        return isinstance(payload, dict) and bool(payload.get("_ansible_no_log"))

    def _host(self, result):
        host = getattr(result, "_host", None)
        try:
            value = host.get_name() if host is not None else ""
        except Exception:
            return ""
        return value if isinstance(value, str) else ""

    def _elapsed(self, task_uuid):
        started = self._starts.get(task_uuid)
        if started is None:
            return None
        return max(0, int((time.monotonic() - started) * 1000))

    def _emit(self, event_type, status, task, result=None):
        run_id = self._run_id()
        if not run_id:
            return
        task_uuid = self._uuid(task)
        if self._gap_profile is not None:
            self._gap_profile.record(event_type, task_uuid)
        # Progress has its own closed projection in _application_progress.
        # Never duplicate the unvalidated debug payload in the task output.
        no_log = self._no_log(task, result) or (
            getattr(task, 'action', '') == 'ansible.builtin.debug' and
            'platform_application_progress' in getattr(task, 'tags', []))
        try:
            elapsed = self._elapsed(task_uuid) if event_type == "TASK_COMPLETED" else None
            if self._timings is not None:
                started = time.monotonic_ns()
            context = self._context(task)
            if self._timings is not None:
                self._timings['context'] += time.monotonic_ns() - started
            self._journal().task_event(
                event_type,
                status,
                task_uuid,
                host=self._host(result) if result is not None else "",
                role=self._role(task),
                name=self._name(task, no_log),
                elapsed_milliseconds=elapsed,
                timings=self._timings,
                no_log=no_log,
                failure_result=getattr(result, "_result", {}) if status == "FAILED" else None,
                task_result=getattr(result, "_result", None),
                **context
            )
            # Only the tagged assertion's closed diagnostic grammar is public.
            if (result is not None and not no_log and
                    getattr(task, 'action', '') == 'ansible.builtin.assert' and
                    'platform_http_backend_diagnostic' in getattr(task, 'tags', [])):
                payload = getattr(result, '_result', {})
                rows = payload.get('results', [payload])
                if not isinstance(rows, list):
                    rows = []
                for row in rows:
                    message = row.get('msg', '') if isinstance(row, dict) else ''
                    if isinstance(message, str) and re.fullmatch(
                            r'HTTP backend (?:[A-Za-z0-9.:\[\]-]{1,253}|<invalid>):[0-9]{1,5}; expected=[0-9]{3}; actual=-?[0-9]{1,3}; timeout=[0-9]{1,10}s; reason=(?:OK|HTTP_STATUS_MISMATCH|TIMEOUT|CONNECTION_REFUSED|DNS_FAILURE|NETWORK_FAILURE|REQUEST_FAILED|CERTIFICATE_VERIFY_FAILED)', message):
                        self._journal().event('DIAGNOSTIC', status, message, **self._context(task))
        except Exception:
            try:
                self._journal().mark_task_observability_degraded("TASK_EVENT_WRITE_FAILED")
            except Exception:
                pass

    def v2_playbook_on_task_start(self, task, is_conditional):
        del is_conditional
        task_uuid = self._uuid(task)
        if task_uuid:
            self._starts[task_uuid] = time.monotonic()
        self._emit("TASK_STARTED", "RUNNING", task)

    def v2_runner_on_ok(self, result):
        payload = result._result if isinstance(result._result, dict) else {}
        self._emit("TASK_COMPLETED", "CHANGED" if payload.get("changed") else "SUCCESS", result._task, result)
        self._application_progress(result, payload)
        # Only this Core module's bounded projection can report an additional
        # nonfatal integration error. Raw task output is handled by _emit.
        if (self._no_log(result._task, result) or not self._run_id() or
                getattr(result._task, "action", "") != "platform.core.resolve_service_integrations"):
            return
        projection = payload.get("resolved_service_integrations", {})
        integrations = projection.get("integrations") if isinstance(projection, dict) else None
        missing = integrations.get("missingHAProxySources", []) if isinstance(integrations, dict) else []
        if not isinstance(missing, list):
            return
        try:
            journal = self._journal()
            for source in missing[:256]:
                if not isinstance(source, str) or not SAFE_ROLE.fullmatch(source):
                    continue
                context = dict(self._context(), serviceDeployment=source)
                journal.event("DIAGNOSTIC", "FAILED", "HAPROXY_ENDPOINT_PROVIDER_NOT_FOUND — HAProxy для endpoint не найден", **context)
                journal.event("DIAGNOSTIC", "SKIPPED", "Интеграция HAProxy пропущена; установка сервиса продолжается", **context)
        except Exception:
            try:
                self._journal().mark_task_observability_degraded("TASK_EVENT_WRITE_FAILED")
            except Exception:
                pass

    def v2_runner_on_skipped(self, result):
        self._emit("TASK_COMPLETED", "SKIPPED", result._task, result)

    def _finish_library_timings(self):
        if self._timings is None:
            return
        totals, action = self._timings, self._library_action
        self._timings = self._library_action = None
        message = ('Application event timings: events={events} context_ns={context} '
                   'lock_ns={lock} write_ns={write}').format(**totals)
        self._journal().event('DIAGNOSTIC', 'SUCCESS', message,
                              **dict(self._context(), actionId=action))

    def _application_progress(self, result, payload):
        task = result._task
        if (not self._run_id() or self._no_log(task, result) or
                self._context()['actionId'] != 'applications:apply' or
                getattr(task, 'action', '') != 'ansible.builtin.debug' or
                'platform_application_progress' not in getattr(task, 'tags', [])):
            return
        marker = payload.get('msg')
        if not isinstance(marker, dict) or set(marker) != {'id', 'state'}:
            return
        identity, state = marker['id'], marker['state']
        if (not isinstance(identity, str) or not re.fullmatch(
                r'applications:(?:prepare|library:[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)*)', identity) or len(identity) > 512 or
                state not in ('started', 'completed')):
            return
        try:
            if identity.startswith('applications:library:'):
                self._finish_library_timings()
                if state == 'started':
                    self._library_action = identity
                    self._timings = dict(events=0, context=0, lock=0, write=0)
            self._journal().event('ACTION_STARTED' if state == 'started' else 'ACTION_COMPLETED',
                                  'RUNNING' if state == 'started' else 'SUCCESS',
                                  'Application progress step ' + state,
                                  **dict(self._context(), actionId=identity))
        except Exception:
            self._journal().mark_task_observability_degraded('TASK_EVENT_WRITE_FAILED')

    def v2_runner_on_failed(self, result, ignore_errors=False):
        del ignore_errors
        self._emit("TASK_COMPLETED", "FAILED", result._task, result)

    def v2_runner_on_unreachable(self, result):
        self.v2_runner_on_failed(result)

    def v2_runner_on_async_ok(self, result):
        self.v2_runner_on_ok(result)

    def v2_runner_on_async_failed(self, result):
        self.v2_runner_on_failed(result)

    def v2_playbook_on_stats(self, stats):
        if self._gap_profile is not None:
            self._gap_profile.record('end', '')
            self._gap_profile.close()
            self._gap_profile = None
        try:
            self._finish_library_timings()
        except Exception:
            self._journal().mark_task_observability_degraded('TASK_EVENT_WRITE_FAILED')
        if os.environ.get('PLATFORM_EXECUTION_VERIFY_EVIDENCE') != '1':
            return
        try:
            from infrastructure_verification import record_stats
            record_stats(self._journal(), self._context()['actionId'],
                         {host: stats.summarize(host) for host in stats.processed})
        except Exception:
            # Missing coverage blocks reuse; do not change an Ansible exit code.
            self._journal().mark_task_observability_degraded('TASK_EVENT_WRITE_FAILED')
