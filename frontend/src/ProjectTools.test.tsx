import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi, beforeEach } from "vitest";
import { ProjectPasswords } from "./ProjectPasswords";
import { ServerBatchButton } from "./ServerBatchButton";
import type { ProjectBackend, ServerBatch } from "./backend";

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
});
const hosts = Array.from({ length: 12 }, (_, i) => "host-" + i);
function backend(): ServerBatch {
  return {
    begin: vi.fn(async () => "batch"),
    probe: vi.fn(async (_, host) => ({
      status: host === "host-0" ? "TRUSTED" : "APPROVAL_REQUIRED",
      probeId: host,
      fingerprint: "key-" + host,
    })),
    check: vi.fn(async (_, hostId) => ({ status: "CHECKED", hostId })),
    end: vi.fn(async () => {}),
  };
}
it("confirms all new fingerprints once and isolates a changed key", async () => {
  const api = backend();
  vi.mocked(api.probe).mockResolvedValueOnce({
    status: "BLOCKED",
    error: { code: "SERVER_BATCH_KEY_CHANGED", message: "blocked" },
  });
  const onResult = vi.fn();
  render(
    <ServerBatchButton
      api={api}
      hosts={hosts}
      disabled={false}
      onResult={onResult}
    />,
  );
  fireEvent.click(screen.getByText("Проверить все серверы"));
  const confirm = await screen.findByText("Подтвердить ключи и проверить");
  expect(api.check).not.toHaveBeenCalled();
  expect(screen.getAllByText(/^key-host-/)).toHaveLength(11);
  fireEvent.click(confirm);
  await screen.findByText(/Проверено успешно — 11 из 12/);
  expect(api.check).toHaveBeenCalledTimes(11);
  expect(api.end).toHaveBeenCalledWith("batch");
  expect(onResult).toHaveBeenCalledTimes(12);
});
it("checks trusted servers without confirmation", async () => {
  const api = backend();
  render(
    <ServerBatchButton
      api={api}
      hosts={hosts.slice(0, 1)}
      disabled={false}
      onResult={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByText("Проверить все серверы"));
  await screen.findByText(/Проверено успешно — 1 из 1/);
  expect(api.check).toHaveBeenCalledOnce();
});
it("cancels before SSH authentication", async () => {
  const api = backend();
  render(
    <ServerBatchButton
      api={api}
      hosts={hosts}
      disabled={false}
      onResult={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByText("Проверить все серверы"));
  fireEvent.click(await screen.findByText("Отмена"));
  expect(api.check).not.toHaveBeenCalled();
  expect(api.end).toHaveBeenCalledOnce();
});
it("checks encryption confirmation, clears inputs and refreshes only on successful load", async () => {
  const save = vi.fn(async () => "SAVED");
  const load = vi
    .fn(async () => "LOADED")
    .mockResolvedValueOnce("DECRYPT_FAILED");
  const onLoaded = vi.fn();
  render(
    <ProjectPasswords
      api={
        {
          saveProjectPasswords: save,
          loadProjectPasswords: load,
        } as unknown as ProjectBackend
      }
      revision="rev"
      disabled={false}
      onLoaded={onLoaded}
    />,
  );
  const type = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить секреты" }));
  type("Пароль шифрования", "test");
  type("Повторите пароль", "other");
  fireEvent.click(screen.getByText("Сохранить"));
  expect(save).not.toHaveBeenCalled();
  type("Повторите пароль", "test");
  fireEvent.click(screen.getByText("Сохранить"));
  fireEvent.click(await screen.findByText("Закрыть"));
  expect(save).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "Загрузить секреты" }));
  expect(screen.getByText(/Обновятся только пароли/)).toBeTruthy();
  type("Пароль шифрования", "wrong");
  fireEvent.click(screen.getByText("Загрузить"));
  await screen.findByText(/Неверный пароль/);
  expect(onLoaded).not.toHaveBeenCalled();
  expect(screen.queryByDisplayValue("wrong")).toBeNull();
  type("Пароль шифрования", "test");
  fireEvent.click(screen.getByText("Загрузить"));
  await waitFor(() => expect(onLoaded).toHaveBeenCalledOnce());
});
