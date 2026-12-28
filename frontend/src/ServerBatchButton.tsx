import { useEffect, useRef, useState } from "react";
import type {
  HostKeyProbeResult,
  ServerBatch,
  ServerInformationResult,
} from "./backend";

type Item = {
  host: string;
  probe?: HostKeyProbeResult;
  result?: ServerInformationResult;
};
type Phase = "scan" | "confirm" | "check" | "done";
const failure = (hostId: string, message: string): ServerInformationResult => ({
  hostId,
  status: "UNAVAILABLE",
  error: { code: "SERVER_BATCH_FAILED", message },
});

export function ServerBatchButton({
  api,
  hosts,
  disabled,
  onResult,
}: {
  api: ServerBatch;
  hosts: string[];
  disabled: boolean;
  onResult: (result: ServerInformationResult) => void;
}) {
  const [phase, setPhase] = useState<Phase>();
  const [items, setItems] = useState<Item[]>([]);
  const [notice, setNotice] = useState("");
  const [current, setCurrent] = useState("");
  const active = useRef<{ id: string; stopped: boolean } | undefined>(
    undefined,
  );
  const dialog = useRef<HTMLDialogElement>(null);
  const running = phase === "scan" || phase === "check";
  const finish = (id: string) => {
    if (id) void api.end(id).catch(() => {});
  };
  useEffect(
    () => () => {
      const job = active.current;
      if (job) {
        job.stopped = true;
        if (job.id) void api.end(job.id).catch(() => {});
      }
    },
    [api],
  );
  const stop = () => {
    const job = active.current;
    if (job) {
      job.stopped = true;
      finish(job.id);
    }
    active.current = undefined;
    dialog.current?.close();
    setPhase(undefined);
  };
  async function run(scan: boolean) {
    if (scan) {
      active.current = { id: "", stopped: false };
      setItems([]);
      setNotice("");
      setPhase("scan");
      dialog.current?.showModal();
    }
    const job = active.current;
    if (!job) return;
    const rows = scan ? hosts.map<Item>((host) => ({ host })) : items.slice();
    const report = (i: number, result: ServerInformationResult) => {
      rows[i] = { ...rows[i], result };
      setItems(rows.slice());
      onResult(result);
    };
    let awaitingApproval = false;
    try {
      if (scan) {
        job.id = await api.begin();
        if (job.stopped) {
          finish(job.id);
          return;
        }
        if (!job.id) {
          setNotice(
            "Сохраните проект и задайте учётные данные SSH. Во время установки проверка недоступна.",
          );
          return;
        }
        for (const [i, row] of rows.entries()) {
          setCurrent(row.host);
          const probe = await api.probe(job.id, row.host);
          if (job.stopped) return;
          if (
            !probe.probeId ||
            !probe.fingerprint ||
            !["TRUSTED", "APPROVAL_REQUIRED"].includes(probe.status)
          ) {
            report(
              i,
              failure(
                row.host,
                probe.error?.code === "SERVER_BATCH_KEY_CHANGED"
                  ? "SSH-ключ изменился. Проверьте сервер отдельно."
                  : "Не удалось получить SSH-ключ.",
              ),
            );
          } else {
            rows[i] = { ...row, probe };
            setItems(rows.slice());
          }
        }
        if (rows.some((row) => row.probe?.status === "APPROVAL_REQUIRED")) {
          awaitingApproval = true;
          setPhase("confirm");
          return;
        }
      }
      setPhase("check");
      for (const [i, row] of rows.entries()) {
        if (!row.probe?.probeId) continue;
        setCurrent(row.host);
        const result = await api.check(job.id, row.probe.probeId);
        if (job.stopped) return;
        if (result.hostId !== row.host) {
          setNotice(
            "Сеанс изменился или истекло время подтверждения. Запустите проверку заново.",
          );
          break;
        }
        report(i, result);
      }
    } catch {
      if (!job.stopped)
        setNotice("Проверка прервана. Проверьте подключение к установщику.");
    } finally {
      if (!job.stopped && !awaitingApproval) {
        finish(job.id);
        active.current = undefined;
        setPhase("done");
      }
    }
  }
  const checked = items.filter((r) => r.result?.status === "CHECKED").length;
  const errors = items.filter((r) => r.result && r.result.status !== "CHECKED");
  const count =
    phase === "scan"
      ? items.filter((r) => r.probe || r.result).length
      : checked + errors.length;
  return (
    <>
      <button
        className="outline"
        disabled={disabled || !hosts.length || !!phase}
        onClick={() => void run(true)}
      >
        Проверить все серверы
      </button>
      <dialog
        ref={dialog}
        className="qol-dialog batch-dialog"
        aria-label="Проверка серверов"
        onCancel={(e) => {
          e.preventDefault();
          stop();
        }}
      >
        <h2>
          {phase === "confirm"
            ? "Подтверждение SSH-ключей"
            : "Проверка серверов"}
        </h2>
        {running && (
          <>
            <p role="status">
              {phase === "scan" ? "Получение ключей" : "Подключение"} · {count}{" "}
              из {hosts.length} · {current}
            </p>
            <progress value={count} max={hosts.length} />
          </>
        )}
        {phase === "confirm" && (
          <p>
            Сверьте новые отпечатки с доверенным источником. Ключи будут
            использоваться для проверки и установки.
          </p>
        )}
        {phase === "done" && (
          <p role="status">
            Проверено успешно — {checked} из {hosts.length}. Ошибок —{" "}
            {errors.length}.
          </p>
        )}
        {notice && (
          <p role="alert" className="field-error">
            {notice}
          </p>
        )}
        <div className="batch-rows">
          {phase === "confirm" &&
            items
              .filter((r) => r.probe?.status === "APPROVAL_REQUIRED")
              .map(({ host, probe }) => (
                <div key={host}>
                  <strong>{host}</strong> · {probe?.safeLabel} ·{" "}
                  {probe?.keyType}
                  <br />
                  <code>{probe?.fingerprint}</code>
                </div>
              ))}
          {errors.map(({ host, result }) => (
            <div key={host} className="field-error">
              <strong>{host}</strong> ·{" "}
              {result?.error?.message || "Ошибка проверки"}
            </div>
          ))}
        </div>
        <div className="actions">
          <button className="outline" onClick={stop}>
            {running
              ? "Остановить"
              : phase === "confirm"
                ? "Отмена"
                : "Закрыть"}
          </button>
          {phase === "confirm" && (
            <button onClick={() => void run(false)}>
              Подтвердить ключи и проверить
            </button>
          )}
        </div>
      </dialog>
    </>
  );
}
