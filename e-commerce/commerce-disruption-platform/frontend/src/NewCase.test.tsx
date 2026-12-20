// Author: Animesh Kumar Dubey
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { NewCase } from "./NewCase";

const created = { id: "case-9", disruptionType: "carrier_outage", summary: "Hub closed", status: "OPEN", createdAt: "2026-12-20T05:00:00Z" };

async function fill(type: string, summary: string) {
  await userEvent.selectOptions(screen.getByLabelText("Disruption type"), type);
  await userEvent.clear(screen.getByLabelText("Summary"));
  await userEvent.type(screen.getByLabelText("Summary"), summary);
}

describe("new case form", () => {
  it("offers readable disruption types", () => {
    render(<NewCase create={vi.fn()} onCreated={vi.fn()} />);
    const options = screen.getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual(["Supplier delay", "Carrier outage", "Warehouse backlog", "Inventory shortage"]);
  });

  it("creates a case, confirms it, clears the summary and tells the parent", async () => {
    const create = vi.fn().mockResolvedValue({ item: created, replayed: false });
    const onCreated = vi.fn();
    render(<NewCase create={create} onCreated={onCreated} />);
    await fill("Carrier outage", "  Hub closed  ");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case case-9 created.")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith({ disruptionType: "carrier_outage", summary: "Hub closed" }, expect.any(String));
    expect(onCreated).toHaveBeenCalledWith(created);
    expect(screen.getByLabelText("Summary")).toHaveValue("");
  });

  it("reuses the key for a retry of the same content and makes a new one after a change or a success", async () => {
    const create = vi
      .fn()
      .mockRejectedValueOnce(new Error("Case service returned 503"))
      .mockResolvedValueOnce({ item: created, replayed: true })
      .mockRejectedValueOnce(new Error("Case service returned 403"))
      .mockRejectedValueOnce("offline");
    render(<NewCase create={create} onCreated={vi.fn()} />);
    await fill("Carrier outage", "Hub closed");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case service returned 503")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case case-9 was already created; no duplicate was made.")).toBeInTheDocument();
    expect(create.mock.calls[1][1]).toBe(create.mock.calls[0][1]);

    await fill("Carrier outage", "Hub closed");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Case service returned 403")).toBeInTheDocument();
    expect(create.mock.calls[2][1]).not.toBe(create.mock.calls[1][1]);

    await fill("Warehouse backlog", "Hub closed");
    await userEvent.click(screen.getByRole("button", { name: "Create case" }));
    expect(await screen.findByText("Could not create the case. Please retry.")).toBeInTheDocument();
    expect(create.mock.calls[3][1]).not.toBe(create.mock.calls[2][1]);
  });

  it("sends one request for a double submission and disables the button while it runs", async () => {
    let finish: (value: unknown) => void = () => {};
    const create = vi.fn().mockReturnValue(new Promise((resolve) => (finish = resolve)));
    render(<NewCase create={create} onCreated={vi.fn()} />);
    await fill("Supplier delay", "ETA slipped");
    const form = screen.getByRole("button", { name: "Create case" }).closest("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(create).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Creating…" })).toBeDisabled();
    finish({ item: created, replayed: false });
    expect(await screen.findByText("Case case-9 created.")).toBeInTheDocument();
  });
});
