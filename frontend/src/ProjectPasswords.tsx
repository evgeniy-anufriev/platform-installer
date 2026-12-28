import { useRef, useState } from "react";
import type { ProjectBackend } from "./backend";
import { secretTooLong, secretLimitMessage } from "./input-limits";

const errors: Record<string, string> = {
  BUSY: "Дождитесь завершения установки или обновления.",
  STALE: "Сохраните изменения и откройте актуальную версию проекта.",
  PASSWORD_INVALID: "Проверьте пароль и его подтверждение.",
  EMPTY: "В сеансе нет сохранённых паролей приложений, сервисов или PKI.",
  UNKNOWN_FIELDS: "Не все секреты соответствуют полям проекта. Проверьте конфигурацию и каталог сервисов. Файл не изменён.",
  ENCRYPT_FAILED: "Не удалось зашифровать секреты. Проверьте размер набора.",
  READ_FAILED:
    "Не удалось прочитать secrets/runtime-inputs.age. Проверьте наличие файла и права доступа.",
  WRITE_FAILED: "Не удалось записать файл. Проверьте права на папку проекта.",
  INCOMPATIBLE:
    "Файл относится к другому проекту или изменились поля секретов.",
  DECRYPT_FAILED:
    "Неверный пароль или файл повреждён. Секреты сеанса не изменены.",
};

export function ProjectPasswords({
  api,
  revision,
  disabled,
  onLoaded,
}: {
  api: ProjectBackend;
  revision: string;
  disabled: boolean;
  onLoaded: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [mode, setMode] = useState<"save" | "load">("load");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState(false);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const save = mode === "save";
  if (!api.saveProjectPasswords || !api.loadProjectPasswords) return null;
  const clear = () => {
    setPassword("");
    setConfirm("");
    setError("");
  };
  const open = (action: "save" | "load") => {
    clear();
    setMode(action);
    setSuccess(false);
    dialog.current?.showModal();
  };
  const invalid =
    secretTooLong(password) || secretTooLong(confirm)
      ? secretLimitMessage
      : save && confirm && password !== confirm
        ? "Пароли не совпадают."
        : "";
  async function submit() {
    if (!password || busy || invalid || (save && !confirm)) return;
    setBusy(true);
    setError("");
    try {
      const status = save
        ? await api.saveProjectPasswords!(revision, { password, confirm })
        : await api.loadProjectPasswords!(revision, password);
      clear();
      if (status !== (save ? "SAVED" : "LOADED")) {
        setError(errors[status] || "Не удалось обработать файл.");
        return;
      }
      if (!save) onLoaded();
      setSuccess(true);
    } catch {
      clear();
      setError(
        "Не удалось выполнить операцию. Проверьте доступность установщика.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        className="outline"
        type="button"
        disabled={disabled}
        onClick={() => open("load")}
      >
        Загрузить секреты
      </button>
      <button
        className="outline"
        type="button"
        disabled={disabled}
        onClick={() => open("save")}
      >
        Сохранить секреты
      </button>
      <dialog
        ref={dialog}
        className="qol-dialog"
        aria-labelledby="password-file-heading"
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
        onClose={clear}
      >
        <h2 id="password-file-heading">
          {save ? "Сохранить секреты" : "Загрузить секреты"}
        </h2>
        <p>
          <code>secrets/runtime-inputs.age</code> в папке проекта
        </p>
        {success ? (
          <>
            <p role="status">
              {save
                ? "Секреты зашифрованы и сохранены."
                : "Секреты загружены в текущий сеанс. Загрузка не продлевает срок действия секретов. После смены узла выполнения загрузите файл снова."}
            </p>
            <div className="actions">
              <button type="button" onClick={() => dialog.current?.close()}>
                Закрыть
              </button>
            </div>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
          >
            <p>
              {save
                ? "В файл попадут только заданные пароли приложений, сервисов и хранилищ PKI. Прежний файл будет заменён. Запомните пароль шифрования."
                : "Обновятся только пароли, которые есть в файле. Остальные пароли сеанса сохранятся."}{" "}
              SSH, sudo и файлы Vault не изменятся.
            </p>
            <label>
              Пароль шифрования
              <input
                type="password"
                autoComplete={save ? "new-password" : "current-password"}
                required
                value={password}
                disabled={busy}
                onChange={(e) => {
                  setPassword(e.target.value);
                  setError("");
                }}
              />
            </label>
            {save && (
              <label>
                Повторите пароль
                <input
                  type="password"
                  autoComplete="new-password"
                  required
                  value={confirm}
                  disabled={busy}
                  onChange={(e) => setConfirm(e.target.value)}
                />
              </label>
            )}
            {(invalid || error) && (
              <p role="alert" className="field-error">
                {invalid || error}
              </p>
            )}
            <div className="actions">
              <button
                className="outline"
                type="button"
                disabled={busy}
                onClick={() => dialog.current?.close()}
              >
                Отмена
              </button>
              <button
                type="submit"
                disabled={busy || !password || !!invalid || (save && !confirm)}
              >
                {busy ? "Подождите…" : save ? "Сохранить" : "Загрузить"}
              </button>
            </div>
          </form>
        )}
      </dialog>
    </>
  );
}
