#!/bin/sh
# Read-only profile of an existing Installer run. Run on the Execution Node.
set -eu
exec python3 - "$@" <<'PY'
import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

BASE = Path('/var/lib/platform-installer/execution/runs')
RESOLVER = 'platform.core.resolve_application_libraries'
FIRST = 'Проверка комплектности пакетов библиотек перед загрузкой значений по умолчанию'
LAST = 'Сбор рассчитанных записей приложений в порядке размещений'
LIBRARY_ACTION_PREFIX = 'applications:library:'
INSTANCE_LOOP = 'Обработка экземпляров приложения с проверкой завершения каждого этапа'
FINAL_VERIFY = 'Проверка размещений библиотеки приложений перед обработкой следующей библиотеки'
VERIFY_CONTAINER = 'Проверка владельца и готовности образа приложения'
LIBRARIES_CLEANUP = 'Удаление временных файлов учётных данных после установки библиотек'


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def library_events(events, library):
    action = LIBRARY_ACTION_PREFIX + library
    selected = []
    boundary = None
    for event in events:
        event_action = event.get('actionId', '')
        kind = event.get('eventType')
        if not selected:
            if event_action == action and kind == 'ACTION_STARTED':
                selected.append(event)
            continue
        if event_action == action and kind == 'ACTION_COMPLETED':
            selected.append(event)
            break
        if kind == 'ACTION_STARTED' and (event_action or '').startswith(LIBRARY_ACTION_PREFIX):
            boundary = event
            break
        if event_action not in ('applications:apply', action):
            continue
        if kind == 'ACTION_COMPLETED' or (
                kind == 'TASK_STARTED' and event.get('task', {}).get('name') == LIBRARIES_CLEANUP):
            boundary = event
            break
        if kind in ('TASK_STARTED', 'TASK_COMPLETED'):
            selected.append(event)
    if not selected:
        raise ValueError(f'В журнале нет события начала установки библиотеки {library}')
    return selected, boundary


def profile(events):
    tasks, active, actions, opened, resolves, resolving = [], {}, [], {}, [], {}
    for event in events:
        kind = event.get('eventType', '')
        context = (event.get('phaseId', ''), event.get('actionId', ''))
        at = timestamp(event['timestamp'])
        if kind == 'ACTION_STARTED':
            row = dict(phase=context[0], action=context[1], start=at, end=None, status='RUNNING')
            actions.append(row)
            opened[context] = row
        elif kind == 'ACTION_COMPLETED' and context in opened:
            opened.pop(context).update(end=at, status=event.get('status', ''))
        elif kind in ('TASK_STARTED', 'TASK_COMPLETED'):
            task = event.get('task', {})
            key = context + (task.get('uuid', ''),)
            if kind == 'TASK_STARTED':
                # Older runtimes have a different final task name. Close at
                # the next role boundary instead of pretending resolve is active.
                if context in resolving and (task.get('role') != RESOLVER or task.get('name') == FIRST):
                    call = resolving.pop(context)
                    call['end'] = call.pop('observedEnd')
                row = dict(phase=context[0], action=context[1], role=task.get('role', ''),
                           name=task.get('name', ''), start=at, end=None, elapsed=None,
                           results=0, failed=0, skipped=0,
                           deployment=event.get('serviceDeployment') or '', hosts=[])
                tasks.append(row)
                active[key] = row
                if row['role'] == RESOLVER and row['name'] == FIRST:
                    call = dict(phase=context[0], action=context[1], start=at, end=None, observedEnd=at)
                    resolves.append(call)
                    resolving[context] = call
            elif key in active:
                row = active[key]
                milliseconds = event.get('elapsedMilliseconds')
                duration = milliseconds / 1000 if isinstance(milliseconds, (int, float)) and milliseconds >= 0 else max(0, at-row['start'])
                row['elapsed'] = max(row['elapsed'] or 0, duration)
                row['end'] = max(row['end'] or at, at)
                row['results'] += 1
                row['hosts'].append((event.get('serviceDeployment') or '', event.get('host') or '—',
                                     event.get('status') or '—', at, duration))
                row['failed'] += event.get('status') == 'FAILED'
                row['skipped'] += event.get('status') == 'SKIPPED'
                if row['role'] == RESOLVER and row['name'] == LAST and context in resolving:
                    resolving.pop(context)['end'] = at
            if task.get('role') == RESOLVER and context in resolving:
                resolving[context]['observedEnd'] = at
    # Never add still-open/include-only task intervals to the completed totals.
    groups = defaultdict(lambda: [0.0, 0, 0, 0])
    for row in tasks:
        if row['elapsed'] is not None:
            g = groups[(row['action'], row['role'], row['name'])]
            g[0] += row['elapsed']; g[1] += 1; g[2] += row['results']; g[3] += row['failed']
    return actions, resolves, tasks, groups


def task_gaps(tasks, start, end):
    gaps = []
    edge, previous = start, None
    completed = sorted((row for row in tasks if row['end'] is not None), key=lambda row: row['start'])
    for row in completed:
        begin, stop = max(start, row['start']), min(end, row['end'])
        if stop < begin:
            continue
        if begin > edge:
            gaps.append((edge, begin, previous, row))
        if stop >= edge:
            edge, previous = stop, row
    if end > edge:
        gaps.append((edge, end, previous, None))
    return gaps


def report_library_gaps(tasks, start, end):
    def label(row, boundary):
        return (row['role'], row['name']) if row else ('', boundary)

    gaps = [(begin, stop, label(before, 'Начало этапа'), label(after, 'Граница этапа'))
            for begin, stop, before, after in task_gaps(tasks, start, end)]
    incomplete = sorted(row['start'] for row in tasks if row['end'] is None)
    durations = [stop - begin for begin, stop, _, _ in gaps]
    outside = sum(durations)
    print(f'Интервалы задач с результатом без перекрытий: {max(0, end - start - outside):.2f} сек.')
    print(f'Вне этих интервалов: {outside:.2f} сек в {len(gaps)} разрывах. '
          f'Задач без результата: {len(incomplete)}.')
    for lower, upper, label in ((0, 1, '< 1'), (1, 5, '1–<5'), (5, 10, '5–<10'), (10, float('inf'), '≥ 10')):
        bucket = [duration for duration in durations if lower <= duration < upper]
        if bucket:
            print(f'Разрывы {label} сек: {len(bucket)} шт., всего {sum(bucket):.2f} сек.')
    if gaps:
        print('До пяти самых длинных разрывов вне интервалов задач:')
        for begin, stop, before, after in sorted(gaps, key=lambda row: row[0] - row[1])[:5]:
            opened = bisect_left(incomplete, stop) - bisect_left(incomplete, begin)
            detail = f' | Начато без результата: {opened}' if opened else ''
            stamp = datetime.fromtimestamp(begin, timezone.utc).isoformat()
            print(f'{stop - begin:8.2f} сек | {stamp} | После: {before[1]} | Перед: {after[1]}{detail}')
    transitions = defaultdict(list)
    short_transitions = defaultdict(lambda: [0.0, 0])
    for begin, stop, before, after in gaps:
        duration = stop - begin
        transitions[(before, after)].append(duration)
        if 1 <= duration < 5:
            totals = short_transitions[(before, after)]
            totals[0] += duration
            totals[1] += 1
    repeated = [(pair, values) for pair, values in transitions.items() if len(values) > 1]
    if repeated:
        print('Повторяющиеся переходы с наибольшей суммой положительных разрывов:')
        print('Сумма, сек | Повторы | Среднее | p50 | p95 | Макс. | ≥10 сек (число / сумма) | Переход')
        for (before, after), values in sorted(repeated, key=lambda row: -sum(row[1]))[:5]:
            ordered = sorted(values)
            count, seconds = len(values), sum(values)
            long_gaps = [duration for duration in values if duration >= 10]
            print(f'{seconds:8.2f} | {count:4d} | {seconds / count:.2f} | '
                  f'{ordered[(count - 1) // 2]:.2f} | {ordered[(95 * count - 1) // 100]:.2f} | '
                  f'{ordered[-1]:.2f} | {len(long_gaps)} / {sum(long_gaps):.2f} | '
                  f'{before[1]} → {after[1]}')
    if short_transitions:
        print('Все переходы с разрывами 1–<5 сек, по убыванию суммарного времени:')
        print('Сумма, сек | Повторы | Роль / задача до → Роль / задача после')
        for (before, after), (seconds, count) in sorted(short_transitions.items(),
                                                       key=lambda row: (-row[1][0], row[0])):
            before_role, before_name = before
            after_role, after_name = after
            print(f'{seconds:10.2f} | {count:7d} | '
                  f'{before_role or "—"} / {before_name} → {after_role or "—"} / {after_name}')


def benchmark_sequence(journal, tail):
    # Synthetic JSONL always ends on a complete record, as after a clean append.
    with journal.open('rb') as stream:
        if tail:
            end = offset = stream.seek(0, os.SEEK_END)
            while offset:
                length = min(4096, offset)
                offset -= length
                stream.seek(offset)
                block = stream.read(length)
                delimiter = block.rfind(b'\n', 0, min(length, end - 1 - offset))
                if delimiter >= 0:
                    offset += delimiter + 1
                    break
            stream.seek(offset)
            return json.loads(stream.readline())['sequence']
        return json.loads(stream.read().rstrip(b'\n').split(b'\n')[-1])['sequence']


def benchmark_journal(directory, size, event_count, status_size, stage_event_count):
    samples = 32
    entry_size = (size + event_count - 1) // event_count
    entry_prefix, entry_suffix = b'{"sequence":1,"pad":"', b'"}\n'
    entry = entry_prefix + b'x' * (entry_size - len(entry_prefix) - len(entry_suffix)) + entry_suffix
    status_data = b'{"pad":"' + b'x' * (status_size - 10) + b'"}'
    measurements = defaultdict(list)

    with tempfile.TemporaryDirectory(prefix='.profile-journal-', dir=directory) as scratch:
        work = Path(scratch)
        journal = work / 'events.jsonl'
        with journal.open('wb') as stream:
            for _ in range(event_count):
                stream.write(entry)

        for sample in range(samples):
            # Alternate order to share cache effects across both read strategies.
            modes = ('full', 'tail') if sample % 2 == 0 else ('tail', 'full')
            for mode in modes:
                began = time.perf_counter()
                for _ in range(2 if mode == 'full' else 1):
                    if benchmark_sequence(journal, tail=mode == 'tail') != 1:
                        raise ValueError('Некорректный номер тестовой записи')
                measurements[mode].append(time.perf_counter() - began)
            read = time.perf_counter()
            with journal.open('ab') as stream:
                stream.write(entry)
                stream.flush()
                os.fsync(stream.fileno())
            appended = time.perf_counter()
            with tempfile.NamedTemporaryFile(dir=work, delete=False) as temporary:
                temporary.write(status_data)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary.name, work / 'status.json')
            saved = time.perf_counter()

            measurements['Дописать событие и fsync'].append(appended - read)
            measurements['Записать статус, fsync и заменить файл'].append(saved - appended)
            for mode in modes:
                measurements[mode + '_total'].append(measurements[mode][-1] + saved - read)

    print(f'Стендовый замер журнала на том же файловом разделе: {samples} записей, '
          f'исходный размер около {size / (1024 * 1024):.2f} МиБ.')
    labels = [('full', 'Два полных чтения'), ('tail', 'Одно чтение хвоста по 4 КиБ'),
              ('Дописать событие и fsync', 'Дописать событие и fsync'),
              ('Записать статус, fsync и заменить файл', 'Записать статус, fsync и заменить файл'),
              ('full_total', 'Полное чтение + запись'), ('tail_total', 'Чтение хвоста + запись')]
    for key, name in labels:
        results = measurements[key]
        average = sum(results) / samples
        percentile = sorted(results)[(samples * 95 + 99) // 100 - 1]
        print(f'{name}: среднее {average * 1000:.2f} мс, p95 {percentile * 1000:.2f} мс.')
    for key, name in (('full_total', 'два полных чтения'), ('tail_total', 'одно чтение хвоста')):
        estimate = sum(measurements[key]) / samples * stage_event_count
        print(f'Ориентир на {stage_event_count} учтённых событий ({name}): {estimate:.2f} сек.')
    print('Замер на временных данных. Ожидание блокировки, нагрузка Ansible и исходного запуска не измерены.')


def application_groups(tasks, library):
    applications = defaultdict(list)
    for row in tasks:
        names = {deployment for deployment, *_ in row['hosts'] if deployment and deployment != library}
        if row['deployment'] and row['deployment'] != library:
            names.add(row['deployment'])
        for name in sorted(names):
            results = [result for result in row['hosts'] if result[0] == name or
                       (len(names) == 1 and row['deployment'] == name and not result[0])]
            # Exact host tags take precedence. An untagged start still gives the
            # task boundary, but is never used to assign an untagged host result.
            selected = dict(row, origin=id(row), hosts=results,
                            end=max((result[3] for result in results), default=None),
                            elapsed=max((result[4] for result in results), default=None))
            applications[name].append(selected)
    return applications


def section_rows(tasks):
    sections = ('Общая подготовка библиотеки', 'Подготовка и запуск размещений',
                'Итоговый Verify', 'Фаза по журналу не определена')
    for section in sections:
        rows = [row for row in tasks if row['section'] == section]
        if rows:
            yield section, rows


def mark_application_sections(tasks):
    instances = next((i for i, row in enumerate(tasks) if row['name'] == INSTANCE_LOOP), None)
    verify = next((i for i, row in enumerate(tasks) if row['name'] == FINAL_VERIFY), None)
    for i, row in enumerate(tasks):
        section = 'Фаза по журналу не определена'
        if verify is not None and i >= verify:
            if row['name'] in (FINAL_VERIFY, VERIFY_CONTAINER):
                section = 'Итоговый Verify'
        elif instances is not None:
            section = 'Общая подготовка библиотеки' if i < instances else 'Подготовка и запуск размещений'
        row['section'] = section
    return instances, verify


def application_task_totals(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row['section'], row['role'], row['name'])].append(row)
    ranked = sorted(groups.items(), key=lambda item: -sum(row['elapsed'] or 0 for row in item[1]))
    for (section, role, name), matches in ranked:
        durations = [row['elapsed'] for row in matches if row['elapsed'] is not None]
        seconds = sum(durations)
        average = f'{seconds / len(durations):.3f}' if durations else '—'
        hosts = sorted({result[1] for row in matches for result in row['hosts'] if result[1] != '—'})
        failed = sum(result[2] == 'FAILED' for row in matches for result in row['hosts'])
        print(f'{seconds:8.2f} | {len(matches):5d} | {len(durations):5d} | {average:>8} | '
              f'{failed:6d} | {", ".join(hosts) or "—"} | {section} / {role or "—"} / {name}')


def application_timeline(rows, start):
    for row in rows:
        at = row['start'] - start
        elapsed = row['elapsed']
        detail = f'{elapsed:.2f} с' if elapsed is not None else 'результат отсутствует'
        print(f"+{at:.2f} с | {detail} | {row['role'] or '—'} / {row['name']}")
        for _, host, status, result_at, duration in row['hosts']:
            print(f'  {host} | {status} | +{result_at - start:.2f} с | {duration:.2f} с')


def report_applications(tasks, library, requested, start, end):
    instances, verify = mark_application_sections(tasks)
    applications = application_groups(tasks, library)
    if not applications:
        print('В журнале нет меток приложений в событиях задач этой библиотеки.')
    if requested:
        # Accept the slot or the full instance ID printed by Installer.
        name = requested if requested in applications else f'{requested}-{library}'
        if name not in applications:
            print(f'Приложение «{requested}» не найдено по меткам. '
                  f'Найдены: {", ".join(sorted(applications)) or "—"}.', file=sys.stderr)
            return False
    if instances is None:
        print('Граница общей подготовки не найдена. Неразмеченные фазы не определены.')
    if verify is None:
        print('Маркер итогового Verify не найден. Проверки в цикле запуска не считаются итоговым Verify.')

    if requested:
        attributed = {row['origin'] for rows in applications.values() for row in rows}
        shared = [row for row in tasks if row['section'] == 'Общая подготовка библиотеки'
                  and id(row) not in attributed]
        if instances is not None:
            duration = tasks[instances]['start'] - start
            print(f'\nОбщая подготовка библиотеки: {duration:.2f} с от начала этапа до цикла экземпляров.')
            print('Общие задачи выполняются для нескольких приложений. Их время не включено в итог приложения.')
            application_timeline(shared, start)
        untagged = sum(id(row) not in attributed for row in tasks
                       if row['section'] != 'Общая подготовка библиотеки')
        if untagged:
            print(f'Задач вне общей подготовки без метки приложения: {untagged}. '
                  'Их время не приписано выбранному приложению.')

    print('Для каждой задачи берётся наибольшая длительность среди результатов её узлов.')
    names = [name] if requested else sorted(applications)
    gaps = task_gaps(tasks, start, end) if requested else []
    for name in names:
        rows = applications[name]
        seconds = sum(row['elapsed'] or 0 for row in rows)
        first = min(row['start'] for row in rows)
        last = max(row['end'] if row['end'] is not None else row['start'] for row in rows)
        print(f'\nБиблиотека: {library} | Приложение: {name}')
        print(f'Общее время по задачам: {seconds:.2f} с. '
              f'От первой до последней записи приложения: {max(0, last-first):.2f} с '
              '(может включать работу других приложений).')
        print('По задачам:')
        print('Сумма, с | Вызовы | С результатом | Среднее, с | Ошибки | Узлы | Фаза / роль / задача')
        application_task_totals(rows)
        if not requested:
            continue
        for section, phase_rows in section_rows(rows):
            print(f'\n{section} (время от начала этапа библиотеки):')
            application_timeline(phase_rows, start)

        relevant = {row['origin'] for row in rows} | {id(row) for row in shared}
        incomplete = sorted(row['start'] for row in tasks if row['end'] is None)
        print('\nРазрывы рядом с задачами приложения или общей подготовки:')
        print('Учитываются интервалы всех задач библиотеки, включая соседние приложения.')
        count, total = 0, 0.0
        for begin, stop, before, after in gaps:
            if id(before) not in relevant and id(after) not in relevant:
                continue
            count += 1
            total += stop - begin
            opened = bisect_left(incomplete, stop) - bisect_left(incomplete, begin)
            suffix = f' | Начато без результата: {opened}' if opened else ''
            left = before['name'] if before else 'Начало этапа'
            right = after['name'] if after else 'Граница этапа'
            print(f'+{begin-start:.2f} с | {stop-begin:.2f} с | {left} → {right}{suffix}')
        print(f'Всего разрывов: {count}, {total:.2f} с. '
              'В них возможна работа Ansible вне зарегистрированных интервалов задач.')
    return True


def report(events, status, cutoff, timing_events, top=None, library=None, application=None):
    actions, resolves, tasks, groups = profile(events)
    print(f"Событий прочитано: {len(events)}. Начатых задач: {len(tasks)}. Задач с результатом: {sum(t['elapsed'] is not None for t in tasks)}")
    print(f"Состояние запуска: {status.get('state', 'неизвестно')}")
    if library:
        stage = next(row for row in actions if row['action'] == LIBRARY_ACTION_PREFIX + library)
        end = stage['end'] if stage['end'] is not None else cutoff
        stage_status = stage['status'] if stage['end'] is not None else 'нет маркера завершения'
        print(f"Длительность этапа библиотеки: {max(0, end - stage['start']):.2f} сек ({stage_status})")
    print(f'Сумма по всем задачам с результатом: {sum(group[0] for group in groups.values()):.2f} сек.')
    for event in timing_events:
        timing = re.fullmatch(r'Application event timings: events=(\d+) context_ns=(\d+) lock_ns=(\d+) write_ns=(\d+)',
                              event.get('safeMessage', ''))
        if timing:
            count, context_ns, lock_ns, write_ns = map(int, timing.groups())
            print(f"{event.get('actionId', '')}: записано событий {count}, контекст {context_ns / 1e9:.6f} с, "
                  f"ожидание flock {lock_ns / 1e9:.6f} с, запись события и статуса {write_ns / 1e9:.6f} с.")
    unmatched = sum(e.get('eventType') == 'TASK_COMPLETED' for e in events) - sum(t['results'] for t in tasks)
    if unmatched:
        print(f'Предупреждение: результатов задач без события начала: {unmatched}')
    if library and application:
        return report_applications(tasks, library, application, stage['start'], end)
    if library:
        report_library_gaps(tasks, stage['start'], end)
    print('\nЭтапы/операции (вложенные интервалы не складывать):')
    for row in actions:
        end = row['end'] if row['end'] is not None else cutoff
        label = row['status'] if row['end'] is not None else 'НЕ ЗАВЕРШЁН'
        print(f"{max(0,end-row['start']):10.2f} сек | {label:14} | {row['phase']} | {row['action']}")
    print('\nВызовы resolve_application_libraries:')
    if not resolves:
        print('Маркеры вызовов не найдены в доступном журнале.')
    for number, row in enumerate(resolves, 1):
        end = row['end'] if row['end'] is not None else cutoff
        label = 'завершён' if row['end'] is not None else 'НЕ ЗАВЕРШЁН'
        print(f"{number:3}. {max(0,end-row['start']):9.2f} сек | {label} | {row['action']}")
    print('\nЗадачи по суммарному времени (в каждой операции отдельно):')
    print('Сумма, сек | Вызовы | Среднее, сек | Результаты хостов | Ошибки хостов | Операция / роль / задача')
    ranked = sorted(groups.items(), key=lambda item: -item[1][0])
    for (action, role, name), (seconds, calls, results, failed) in ranked[:top]:
        print(f'{seconds:10.2f} | {calls:6} | {seconds/calls:12.3f} | {results:16} | {failed:6} | {action} / {role} / {name}')
    if top is not None and top < len(ranked):
        print(f'Показано {top} из {len(ranked)} строк. Итог включает все задачи с результатом.')
    if library:
        return report_applications(tasks, library, None, stage['start'], end)
    if top is not None:
        return True
    print('\nПоследние начатые задачи без результата (включают include-задачи, это не обязательно зависание):')
    for row in [t for t in tasks if t['elapsed'] is None][-10:]:
        print(f"{datetime.fromtimestamp(row['start'],timezone.utc).isoformat()} | {row['action']} | {row['role']} | {row['name']}")
    print('\nВызовы считаются по TASK_STARTED, а не по числу событий или хостов.')
    print('Для параллельных хостов берётся максимальная длительность задачи, не сумма результатов хостов.')
    print('Сумма задач не равна времени этапа: возможны вложенные задачи, параллельность и промежутки между задачами.')
    print('Незавершённые интервалы ограничены последним событием/статусом, а не текущими часами.')
    print('При обрезанном журнале или пропусках событий профиль неполон. Вывод модулей и значения переменных не печатаются.')
    return True


VAR_FIELDS = {
    'vars': 'прочее внутри get_vars', 'vars_magic': 'служебные переменные',
    'vars_inventory': 'плагины inventory', 'vars_path': 'плагины по пути playbook',
    'vars_groups': 'группы inventory', 'vars_host': 'узел inventory',
    'vars_facts': 'обработка facts', 'vars_play': 'переменные play',
    'vars_defaults': 'defaults ролей', 'vars_role': 'переменные ролей',
    'vars_params': 'параметры роли и include', 'vars_task': 'переменные задачи',
    'vars_search': 'пути поиска', 'vars_merge': 'объединение словарей',
    'vars_reserved': 'проверка имён', 'vars_gc': 'сборка мусора Python',
}
HOSTVAR_FIELDS = {'via_' + key: name for key, name in VAR_FIELDS.items()}
GAP_FIELDS = {
    'hostvars': 'поиск узла hostvars',
    'vars': 'сбор переменных', 'taskvars': 'переменные задачи', 'jinja': 'Jinja',
    'role': 'раскрытие ролей', 'include': 'разбор include', 'tasks': 'загрузка задач',
    'queue': 'постановка в очередь', 'wait': 'ожидание результатов',
    'iterator': 'выбор следующей задачи', 'results': 'обработка результатов',
    'journal': 'журнал Installer', 'lock': 'блокировка журнала',
    'callback': 'обработчики событий', 'yaml': 'чтение YAML', 'other': 'прочее',
}


def gap_rows(path):
    previous_end = None
    with path.open('rb') as stream:
        for line in stream:
            try:
                kind, uid, begin, end, cpu, parts = json.loads(line)
                if (kind not in ('TASK_STARTED', 'TASK_COMPLETED', 'worker', 'end')
                        or not isinstance(uid, str) or not isinstance(parts, dict)
                        or not parts.keys() <= (GAP_FIELDS.keys() | VAR_FIELDS.keys() | HOSTVAR_FIELDS.keys())
                        or not all(type(x) is int and 0 <= x < 2**63
                                   for x in [begin, end, cpu, *parts.values()])
                        or sum(parts.values()) != end - begin):
                    raise ValueError()
            except (ValueError, TypeError):
                print('Повреждённая или незавершённая строка профиля пропущена.', file=sys.stderr)
                previous_end = None
                continue
            if kind != 'worker':
                if previous_end is not None and previous_end != begin:
                    yield 'reset', '', 0, 0, {}
                previous_end = end
            yield kind, uid, end - begin, cpu, parts


def controller_intervals(rows, completed):
    # A dynamic include can publish a start without any runner result. Retain
    # its costs in the transition to the next task with a recorded result.
    previous = None
    elapsed = cpu = 0
    partial = defaultdict(int)
    for kind, uid, duration, used, parts in rows:
        if kind == 'worker':
            yield kind, uid, duration, used, parts
            continue
        if kind in ('end', 'reset'):
            previous = None
            elapsed = cpu = 0
            partial.clear()
            yield kind, uid, 0, 0, {}
            continue
        elapsed += duration
        cpu += used
        for key, value in parts.items():
            partial[key] += value
        if kind == 'TASK_STARTED' and uid not in completed:
            continue
        if kind == 'TASK_STARTED' and previous:
            yield 'gap', (previous, uid), elapsed, cpu, dict(partial)
        elif kind == 'TASK_COMPLETED':
            yield 'active', uid, elapsed, cpu, dict(partial)
        previous = uid if kind == 'TASK_COMPLETED' else None
        elapsed = cpu = 0
        partial.clear()


def report_ansible_gaps(path, events, application, top):
    if not path.is_file() or path.is_symlink():
        raise ValueError('Нет файла ansible-gaps.jsonl рядом с журналом. '
                         'Профилирование нужно включить до начала applications:apply.')
    names, stamps, selected, completed = {}, {}, set(), set()
    for event in events:
        task = event.get('task') or {}
        uid = task.get('uuid')
        if not uid or event.get('actionId') != 'applications:apply':
            continue
        name = task.get('name') or 'Задача без названия'
        names[uid] = ' '.join(name.split())[:180]
        stamps[uid] = event.get('timestamp', '')
        if event.get('eventType') == 'TASK_COMPLETED':
            completed.add(uid)
        if not application or application == event.get('serviceDeployment'):
            selected.add(uid)
    if not selected:
        raise ValueError('В журнале нет задач applications:apply с указанными фильтрами.')

    def breakdown(parts):
        def display(values, labels):
            return ', '.join(f'{labels[k]} {ns / 1e9:.4f} с'
                             for k, ns in sorted(values.items(), key=lambda item: -item[1]) if ns)

        categories = {key: ns for key, ns in parts.items() if key not in VAR_FIELDS and key not in HOSTVAR_FIELDS}
        detail = {key: ns for key, ns in parts.items() if key in VAR_FIELDS}
        via_hostvars = {key: ns for key, ns in parts.items() if key in HOSTVAR_FIELDS}
        if detail or via_hostvars:
            categories['vars'] = sum(detail.values()) + sum(via_hostvars.values())
        summary = display(categories, GAP_FIELDS)
        if detail.keys() - {'vars'} or (detail and via_hostvars):
            summary += '\n  Из них get_vars напрямую: ' + display(detail, VAR_FIELDS)
        if via_hostvars:
            summary += '\n  Из них get_vars через hostvars: ' + display(via_hostvars, HOSTVAR_FIELDS)
        return summary

    gaps, totals = [], defaultdict(int)
    workers = defaultdict(lambda: [0, 0, 0, defaultdict(int)])
    active = defaultdict(lambda: [0, 0, defaultdict(int)])
    finished = False
    for kind, uid, duration, cpu, parts in controller_intervals(gap_rows(path), completed):
        if kind == 'worker':
            if uid in selected:
                row = workers[uid]
                row[0] += 1
                row[1] = max(row[1], duration)
                row[2] += cpu
                for key, value in parts.items():
                    row[3][key] += value
            continue
        finished = kind == 'end'
        if kind == 'active' and uid in selected:
            row = active[uid]
            row[0] += duration
            row[1] += cpu
            for key, value in parts.items():
                row[2][key] += value
        if kind == 'gap':
            before, after = uid
            if before in names and after in names and (before in selected or after in selected):
                gaps.append((duration, cpu, before, after, parts))
                for key, value in parts.items():
                    totals[key] += value

    if not finished:
        print('Профиль неполный. Запуск продолжается, прерван или достигнут лимит записи.')
    if not gaps and not workers and not active:
        raise ValueError('Профиль не содержит интервалов выбранных задач. Проверьте соответствие журнала запуску.')
    print(f'Разрывы Ansible между последним результатом и следующим стартом: {len(gaps)}, '
          f'всего {sum(g[0] for g in gaps)/1e9:.3f} с, CPU контроллера {sum(g[1] for g in gaps)/1e9:.3f} с.')
    print('Время контроллера по операциям без двойного подсчёта вложенных вызовов')
    print(breakdown(totals))
    for duration, cpu, before, after, parts in sorted(gaps, key=lambda g: -g[0])[:top]:
        print(f'\n{duration/1e9:.4f} с, CPU {cpu/1e9:.4f} с | {names[before]} → {names[after]}')
        print(f'  {stamps[before]} | {before} → {after}')
        print('  ' + breakdown(parts))
    print('\nКонтроллер внутри задач по времени CPU, отдельно от разрывов')
    for uid, (elapsed, cpu, parts) in sorted(active.items(), key=lambda i: -i[1][1])[:top]:
        print(f'{names[uid]} | {uid} | {elapsed/1e9:.4f} с, CPU {cpu/1e9:.4f} с')
        print('  ' + breakdown(parts))
    print('\nРабочие процессы по суммарному CPU внутри задач. Эти интервалы могут пересекаться.')
    for uid, (count, longest, cpu, parts) in sorted(workers.items(), key=lambda i: -i[1][2])[:top]:
        print(f'{names[uid]} | {uid} | запусков {count}, максимум {longest/1e9:.4f} с, '
              f'сумма CPU {cpu/1e9:.4f} с')
        print('  Сумма времени по процессам: ' + breakdown(parts))
    return 0


def main():
    parser = argparse.ArgumentParser(description='Профиль этапов уже запущенной установки без повторного выполнения Core')
    parser.add_argument('run', nargs='?', help='ID запуска installer-…; без аргумента — выбор из списка')
    parser.add_argument('--events', help='Путь к events.jsonl, в том числе сохранённой копии журнала')
    parser.add_argument('--library', help='Показать только этап установки и проверки указанной библиотеки')
    parser.add_argument('--application', help='Подробный цикл приложения (ID экземпляра или имя слота); требует --library')
    parser.add_argument('--top', metavar='N', type=int, help='Лимит общей таблицы задач (с --library по умолчанию 10); группировку приложений не ограничивает')
    parser.add_argument('--benchmark-journal', action='store_true',
                        help='Дополнительно замерить операции журнала на временных файлах рядом с ним')
    parser.add_argument('--ansible-gaps', action='store_true',
                        help='Показать замеры контроллера и рабочих процессов из ansible-gaps.jsonl')
    args = parser.parse_args()
    if args.ansible_gaps and args.benchmark_journal:
        parser.error('--ansible-gaps и --benchmark-journal запускаются отдельно')
    if args.application and not args.library:
        parser.error('--application требует --library')
    if args.top is not None and args.top < 1:
        parser.error('--top должен быть положительным')
    if args.run and args.events:
        parser.error('Укажите либо ID запуска, либо --events')
    if args.events:
        path = Path(args.events)
    else:
        if args.run:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', args.run):
                parser.error('Некорректный ID запуска')
            path = BASE / args.run / 'events.jsonl'
        else:
            candidates = sorted(BASE.glob('*/events.jsonl'), key=lambda p:p.stat().st_mtime, reverse=True)
            if not candidates:
                raise ValueError('Журналы запусков не найдены')
            for number, candidate in enumerate(candidates, 1):
                print(f'{number}. {candidate.parent.name}')
            choice = 1
            if len(candidates) > 1:
                print('Номер запуска: ', end='', flush=True)
                with open('/dev/tty') as terminal:
                    choice = int(terminal.readline().strip())
                if not 1 <= choice <= len(candidates):
                    raise ValueError('Неверный номер запуска')
            path = candidates[choice-1]
    events, broken = [], 0
    with path.open('rb') as source:
        # Read only the current prefix, without locking or modifying a live run.
        raw = source.read(os.fstat(source.fileno()).st_size)
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b'\n'):
            broken += 1
            continue
        try:
            event = json.loads(line)
            timestamp(event['timestamp'])
            events.append(event)
        except (ValueError, KeyError, TypeError):
            broken += 1
    if not events:
        raise ValueError('Нет полных событий с корректным временем')
    status = {}
    try:
        status = json.loads((path.parent / 'status.json').read_text())
    except (OSError, ValueError):
        pass
    journal_event_count = len(events)
    # An incomplete library can publish timing totals after its task boundary.
    timing_events = [event for event in events if event.get('eventType') == 'DIAGNOSTIC'
                     and (not args.library or event.get('actionId') == LIBRARY_ACTION_PREFIX + args.library)]
    if args.library:
        events, boundary = library_events(events, args.library)
    cutoff = max(timestamp(e['timestamp']) for e in events)
    if args.library and boundary is not None:
        cutoff = max(cutoff, timestamp(boundary['timestamp']))
    elif not args.library:
        try:
            cutoff = max(cutoff,timestamp(status['updatedAt']))
        except (ValueError, KeyError, TypeError):
            pass
    print(f'Журнал: {path}')
    if args.library:
        print(f'Библиотека: {args.library}')
    if broken:
        print(f'Предупреждение: пропущено неполных/некорректных строк: {broken}')
    top = 10 if args.library and args.top is None else args.top
    if args.ansible_gaps:
        return report_ansible_gaps(path.with_name('ansible-gaps.jsonl'), events, args.application, args.top or 10)
    if not report(events, status, cutoff, timing_events, top=top, library=args.library, application=args.application):
        return 2
    if args.benchmark_journal:
        benchmark_journal(path.parent, len(raw), journal_event_count, len(json.dumps(status)), len(events))
    return 0


try:
    sys.exit(main())
except (OSError, ValueError) as error:
    print(f'Ошибка: {error}', file=sys.stderr)
    sys.exit(2)
PY
