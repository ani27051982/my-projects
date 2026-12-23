// Author: Animesh Kumar Dubey
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Knowledge } from "./Knowledge";
import { backend, refuse } from "./test-backend";

vi.mock("keycloak-js", async () => ({ default: (await import("./test-backend")).FakeKeycloak }));

const URL = "/api/v1/knowledge/documents";
const document = (status: string, changes = {}) => ({
  id: "doc-1", sourceId: "transfer-policy", version: 2, title: "Transfer policy", category: "inventory_policy", status,
  problem: null, uploadedAt: "2026-12-20T05:00:00Z", ...changes,
});

async function upload() {
  await userEvent.type(screen.getByLabelText("Document name"), "transfer-policy");
  await userEvent.type(screen.getByLabelText("Title"), "Transfer policy ");
  await userEvent.selectOptions(screen.getByLabelText("Category"), "carrier policy");
  await userEvent.type(screen.getByLabelText("Text"), "Transfers ship within a day.");
  await userEvent.click(screen.getByRole("button", { name: "Save new version" }));
}

describe("knowledge panel", () => {
  it("saves a new version and follows it until it is in use", async () => {
    const network = backend({ [`GET ${URL}`]: [[], [document("PENDING")], [document("INDEXED")], [document("ACTIVE")]], [`POST ${URL}`]: [document("PENDING")] });
    render(<Knowledge canUpload />);
    expect(await screen.findByText("No documents have been uploaded yet.")).toBeInTheDocument();
    await upload();
    expect(await screen.findByText("waiting to be indexed")).toBeInTheDocument();
    expect(screen.getByLabelText("Text")).toHaveValue("");
    expect(network.of(`POST ${URL}`)[0].body).toEqual({
      sourceId: "transfer-policy", title: "Transfer policy", category: "carrier_policy", text: "Transfers ship within a day.",
    });
    expect(await screen.findByText("in use", {}, { timeout: 6000 })).toBeInTheDocument();
    expect(network.of(`GET ${URL}`)).toHaveLength(4);
  }, 10_000);

  it("is a plain list for people who may only read, and stops looking when it is closed", async () => {
    const network = backend({ [`GET ${URL}`]: [[document("PENDING", { problem: "The index did not answer; it is tried again" }), document("FAILED", { id: "doc-2" })]] });
    const page = render(<Knowledge canUpload={false} />);
    expect(await screen.findByText("The index did not answer; it is tried again")).toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.queryByLabelText("Text")).not.toBeInTheDocument();
    page.unmount();
    await act(() => new Promise((resolve) => setTimeout(resolve, 2100)));
    expect(network.calls).toHaveLength(1);
  });

  it("keeps the text when an upload is refused", async () => {
    backend({ [`GET ${URL}`]: [refuse(503), "boom"], [`POST ${URL}`]: [refuse(409, { code: "DOCUMENT_VERSION_CONFLICT" }), refuse(400), "boom"] });
    const page = render(<Knowledge canUpload />);
    expect(await screen.findByText("Knowledge service returned 503")).toBeInTheDocument();
    await upload();
    expect(await screen.findByText(/uploaded this document at the same moment/)).toBeInTheDocument();
    for (const text of ["Knowledge service returned 400", "Could not save the document. Please retry."]) {
      await userEvent.click(screen.getByRole("button", { name: "Save new version" }));
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
    expect(screen.getByLabelText("Text")).toHaveValue("Transfers ship within a day.");
    page.unmount();
    render(<Knowledge canUpload />);
    expect(await screen.findByText("Could not load the documents. Please retry.")).toBeInTheDocument();
  });
});
