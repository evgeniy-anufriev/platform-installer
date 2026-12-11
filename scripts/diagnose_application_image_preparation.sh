#!/bin/sh
# Run on the Execution Node. This reads only the stored image preparation inputs.
set -eu

if [ "$#" -gt 1 ]; then
    echo "Usage: sudo sh $0 [operation-id]" >&2
    exit 2
fi

exec python3 -B - "${1-}" <<'PY'
import json
from pathlib import Path
import re
import sys

root = Path('/var/lib/platform-installer/execution/runs')
operation = sys.argv[1]
if operation and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', operation):
    raise SystemExit('Некорректный ID операции')

try:
    if operation:
        selected = root / operation / 'application-image-inputs.json'
        path = selected if selected.is_file() else None
    else:
        path = max(root.glob('*/application-image-inputs.json'),
                   key=lambda item: item.stat().st_mtime, default=None)
    if path is None:
        raise SystemExit('Файл входов подготовки образов не найден')
    data = json.loads(path.read_text(encoding='utf-8'))
except (OSError, ValueError):
    raise SystemExit('Не удалось прочитать файл входов подготовки образов') from None

availability = data.get('availabilityOnly', False)
print('Операция:', path.parent.name)
print('Ревизия:', data.get('projectRevision', '-'))
print('Режим:', 'доступность registry' if availability else 'подготовка образов')
placements = data.get('placements', [])
if not placements:
    print('Проверяемых размещений нет')
else:
    print('Узел\tРеестр\tОбраз')
    for item in placements:
        request = item.get('request') or {}
        print(item.get('hostId', '-'),
              item.get('endpoint') or request.get('endpoint', '-'),
              item.get('reference', '-'), sep='\t')
PY
