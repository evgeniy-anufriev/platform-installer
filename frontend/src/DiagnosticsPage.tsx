import { useRef, useState, type FormEvent } from "react";
import { demoMetricGroups, demoMetricTime } from "./diagnosticsDemo";
import "./diagnostics.css";

type MonitoringServer = { name: string; host: string; port: number };
type MetricGroup = (typeof demoMetricGroups)[number];
const testServer = {
  name: "Test Prometheus",
  host: "192.168.1.100",
  port: 9090,
};
const statuses = {
  ok: { tone: "success", label: "OK" },
  warn: { tone: "warning", label: "Внимание" },
  error: { tone: "danger", label: "Ошибка" },
};

function validMonitoringHost(host: string) {
  if (/^[0-9.]+$/.test(host)) {
    const parts = host.split(".");
    return (
      parts.length === 4 &&
      parts.every(
        (part) => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255,
      )
    );
  }
  const dns = host.replace(/\.$/, "");
  return (
    dns.length <= 253 &&
    dns
      .split(".")
      .every((part) => /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/i.test(part))
  );
}

function AddMonitoringServer({
  onAdd,
}: {
  onAdd: (server: MonitoringServer) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const name = String(data.get("name")).trim();
    const host = String(data.get("host")).trim();
    const port = Number(data.get("port"));
    if (!name) return setError("Укажите наименование сервера.");
    if (!validMonitoringHost(host))
      return setError("Введите IPv4-адрес или DNS-имя без протокола и порта.");
    onAdd({ name, host, port });
    dialog.current?.close();
  }

  return (
    <>
      <button
        type="button"
        className="primary"
        onClick={() => dialog.current?.showModal()}
      >
        <span aria-hidden="true">＋ </span>Добавить сервер мониторинга
      </button>
      <dialog
        ref={dialog}
        className="qol-dialog"
        aria-labelledby="monitoring-heading"
        onClose={() => {
          dialog.current?.querySelector("form")?.reset();
          setError("");
        }}
      >
        <h2 id="monitoring-heading">Добавить сервер мониторинга</h2>
        <form autoComplete="off" onSubmit={submit} onInput={() => setError("")}>
          <label>
            Наименование сервера
            <input
              name="name"
              required
              maxLength={128}
              placeholder="Например, Prometheus-01"
            />
          </label>
          <label>
            IP-адрес / DNS-имя
            <input
              name="host"
              required
              maxLength={254}
              placeholder="192.168.1.100"
            />
          </label>
          <label>
            Порт
            <input
              name="port"
              required
              type="number"
              min={1}
              max={65535}
              defaultValue={9090}
            />
          </label>
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          <p>
            В режиме «Демо» сервер виден только в этом окне до его закрытия.
            Подключение не выполняется.
          </p>
          <div className="actions">
            <button
              type="button"
              className="outline"
              onClick={() => dialog.current?.close()}
            >
              Отмена
            </button>
            <button type="submit">Сохранить</button>
          </div>
        </form>
      </dialog>
    </>
  );
}

export function DiagnosticsPage({ active }: { active: boolean }) {
  // Keep the demo selection in this window, independent of the project lifecycle.
  const [servers, setServers] = useState<MonitoringServer[]>([testServer]);
  const [selected, setSelected] = useState(testServer);
  const [group, setGroup] = useState<MetricGroup>();
  const [updated, setUpdated] = useState("");
  if (!active) return null;

  function selectServer(server: MonitoringServer) {
    setSelected(server);
    setGroup(undefined);
  }

  function refresh() {
    setUpdated(new Date().toLocaleString("ru-RU"));
  }

  return (
    <section className="diagnostics-page" aria-labelledby="diagnostics-heading">
      <div className="title utility-page-title">
        <div>
          <div className="diagnostics-heading">
            <h1 id="diagnostics-heading">Диагностика</h1>
            <span className="status-chip status-chip--info">Демо</span>
          </div>
          <p>
            Мониторинг серверов на тестовых данных. Запросы к серверам не
            отправляются.
          </p>
        </div>
        <AddMonitoringServer
          onAdd={(server) => {
            setServers((current) => [...current, server]);
            selectServer(server);
          }}
        />
      </div>
      <div className="diagnostics-layout">
        <section className="diagnostics-panel" aria-label="Серверы мониторинга">
          <h2>Серверы мониторинга</h2>
          <div className="diagnostics-list">
            {servers.map((server, index) => (
              <button
                type="button"
                key={index}
                aria-pressed={server === selected}
                onClick={() => selectServer(server)}
              >
                <span className="diagnostics-name">{server.name}</span>{" "}
                <span>
                  {server.host}:{server.port}
                </span>{" "}
                <span className="diagnostics-connection">Без подключения</span>
              </button>
            ))}
          </div>
        </section>
        <section className="diagnostics-panel" aria-label="Группы метрик">
          <h2>Группы метрик</h2>
          <div className="diagnostics-list diagnostics-groups">
            {demoMetricGroups.map((item) => (
              <button
                type="button"
                key={item.id}
                aria-pressed={group === item}
                onClick={() => {
                  setGroup(item);
                  refresh();
                }}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d={item.icon} />
                </svg>
                <span className="diagnostics-name">{item.name}</span>{" "}
                <span>{item.metrics.length} метрик</span>
              </button>
            ))}
          </div>
        </section>
        <section
          className="diagnostics-panel"
          aria-labelledby="metrics-heading"
        >
          <h2 id="metrics-heading">
            {group ? `Метрики: ${group.name}` : "Выберите группу метрик"}
          </h2>
          {!group ? (
            <p className="diagnostics-empty">
              Нажмите на группу метрик для отображения данных
            </p>
          ) : (
            <>
              <div className="diagnostics-toolbar">
                <span>
                  {selected.name} · {group.name}
                </span>
                <span className="muted" role="status">
                  Обновлено: {updated}
                </span>
                <button className="outline" type="button" onClick={refresh}>
                  Обновить
                </button>
              </div>
              <div className="diagnostics-table">
                <table aria-labelledby="metrics-heading">
                  <thead>
                    <tr>
                      <th>Метрика</th>
                      <th>Значение</th>
                      <th>Единица</th>
                      <th>Статус</th>
                      <th>Время</th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.metrics.map((metric) => {
                      const status = statuses[metric.status];
                      return (
                        <tr key={metric.name}>
                          <td>{metric.name}</td>
                          <td>{metric.value}</td>
                          <td>{metric.unit || "—"}</td>
                          <td>
                            <span
                              className={`status-chip status-chip--${status.tone}`}
                            >
                              {status.label}
                            </span>
                          </td>
                          <td>{demoMetricTime}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      </div>
    </section>
  );
}
