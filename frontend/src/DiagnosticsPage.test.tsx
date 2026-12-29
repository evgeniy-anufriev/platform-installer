import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { DiagnosticsPage } from "./DiagnosticsPage";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("shows only demo readings and refreshes the display time without a network request", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  vi.useFakeTimers();
  render(<DiagnosticsPage active />);
  expect(screen.getByText("Демо")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: /Test Prometheus/, pressed: true }),
  ).toBeTruthy();
  expect(screen.queryByRole("table")).toBeNull();
  for (const [name, count] of [
    ["Kafka", 8],
    ["PostgreSQL", 7],
    ["Redis", 5],
    ["ClickHouse", 6],
    ["Система", 9],
  ] as const) {
    fireEvent.click(
      screen.getByRole("button", { name: `${name} ${count} метрик` }),
    );
    const table = screen.getByRole("table", { name: `Метрики: ${name}` });
    expect(within(table).getAllByRole("row")).toHaveLength(count + 1);
  }
  expect(screen.getByRole("row", { name: /Open Files .*Ошибка/ })).toBeTruthy();
  expect(
    screen.getByRole("row", { name: /Disk Write I\/O .*Внимание/ }),
  ).toBeTruthy();
  const updated = screen.getByRole("status").textContent;
  const readings = screen.getByRole("table").textContent;
  vi.advanceTimersByTime(2000);
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  expect(screen.getByRole("status").textContent).not.toBe(updated);
  expect(screen.getByRole("table").textContent).toBe(readings);
  expect(fetch).not.toHaveBeenCalled();
});

it("keeps added monitoring servers in the window only and resets the group on server change", async () => {
  const user = userEvent.setup();
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const view = render(<DiagnosticsPage active />);
  const dialog = view.container.querySelector("dialog")!;
  // jsdom does not implement native modal methods.
  dialog.showModal = () => {
    dialog.open = true;
  };
  dialog.close = () => {
    dialog.open = false;
    fireEvent(dialog, new Event("close"));
  };
  const add = screen.getByRole("button", {
    name: "Добавить сервер мониторинга",
  });
  await user.click(add);
  const name = screen.getByLabelText("Наименование сервера");
  const host = screen.getByLabelText("IP-адрес / DNS-имя");
  const port = screen.getByLabelText("Порт");
  const save = screen.getByRole("button", { name: "Сохранить" });
  expect(port).toHaveProperty("value", "9090");
  await user.type(name, "Площадка");
  await user.type(host, "192.168.1.256");
  await user.click(save);
  expect(screen.getByRole("alert").textContent).toContain("IPv4");
  await user.clear(host);
  await user.type(host, "monitor.example");
  await user.clear(port);
  await user.type(port, "65536");
  await user.click(save);
  expect(dialog.open).toBe(true);
  await user.clear(port);
  await user.type(port, "9200");
  await user.click(save);
  expect(dialog.open).toBe(false);
  expect(
    screen.getByRole("button", {
      name: /Площадка monitor.example:9200/,
      pressed: true,
    }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: /Redis/ }));
  view.rerender(<DiagnosticsPage active={false} />);
  expect(screen.queryByRole("table")).toBeNull();
  view.rerender(<DiagnosticsPage active />);
  expect(screen.getByText("Площадка · Redis")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: /Test Prometheus/ }));
  expect(screen.queryByRole("table")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
  view.unmount();
  render(<DiagnosticsPage active />);
  expect(screen.queryByText("Площадка")).toBeNull();
});
