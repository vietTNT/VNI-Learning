import React, { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { fetchBookCoverCatalog } from "../../lib/bookApi";
import BookCoverStep from "./BookCoverStep";
import { MAX_COVER_BYTES } from "./bookCoverValidation";

vi.mock("../../lib/bookApi", () => ({ fetchBookCoverCatalog: vi.fn() }));

const CATALOG = [
  { key: "sakura_night_n2", label: "Sakura đêm N2" },
  { key: "fuji_sunrise", label: "Phú Sĩ bình minh" },
  { key: "torii_sunset", label: "Cổng Torii hoàng hôn" },
  { key: "washi_sakura", label: "Giấy Washi hoa anh đào" },
];

const draft = {
  name: "Sổ tay N3",
  level: "n3",
  cover: { type: "system", key: "sakura_night_n2" },
  coverFile: null,
  coverPreviewUrl: "",
};

function pngFile(name = "cover.png", type = "image/png", extraBytes = 0) {
  return new File([
    new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    new Uint8Array(extraBytes),
  ], name, { type });
}

function CoverHarness({ initialDraft = draft }) {
  const [value, setValue] = useState(initialDraft);
  return <BookCoverStep draft={value} onChange={(patch) => setValue((current) => ({ ...current, ...patch }))} />;
}

beforeEach(() => {
  fetchBookCoverCatalog.mockResolvedValue(CATALOG);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("BookCoverStep", () => {
  test("loads the authenticated system catalog and exposes radio semantics", async () => {
    render(<CoverHarness />);

    expect(screen.getByRole("tab", { name: "Ảnh có sẵn" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findAllByRole("radio")).toHaveLength(4);
    expect(fetchBookCoverCatalog).toHaveBeenCalledOnce();
    expect(screen.getAllByRole("radio", { checked: true })).toHaveLength(1);
    expect(screen.getByRole("radio", { name: /Sakura đêm N2/ })).toHaveAttribute("aria-checked", "true");
  });

  test("selects exactly one system cover and updates the book preview", async () => {
    render(<CoverHarness />);
    const fuji = await screen.findByRole("radio", { name: /Phú Sĩ bình minh/ });

    fireEvent.click(fuji);

    expect(screen.getAllByRole("radio", { checked: true })).toHaveLength(1);
    expect(fuji).toHaveAttribute("aria-checked", "true");
    const preview = screen.getByRole("article", { name: "Xem trước sách" });
    expect(within(preview).getByText("Sổ tay N3")).toBeInTheDocument();
    expect(within(preview).getByText("N3")).toBeInTheDocument();
    expect(within(preview).getByRole("img", { name: "Xem trước Phú Sĩ bình minh" })).toBeInTheDocument();
  });

  test("switches tabs with arrow keys and keeps proper active semantics", () => {
    render(<CoverHarness />);
    const systemTab = screen.getByRole("tab", { name: "Ảnh có sẵn" });
    const customTab = screen.getByRole("tab", { name: "Tải ảnh của bạn" });

    systemTab.focus();
    fireEvent.keyDown(systemTab, { key: "ArrowRight" });

    expect(customTab).toHaveAttribute("aria-selected", "true");
    expect(customTab).toHaveFocus();
    expect(screen.getByRole("tabpanel", { name: "Tải ảnh của bạn" })).toBeInTheDocument();
  });

  test("accepts a valid image after checking its byte signature", async () => {
    const onChange = vi.fn();
    render(<BookCoverStep draft={draft} onChange={onChange} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    const file = pngFile();

    fireEvent.change(screen.getByLabelText("Chọn ảnh bìa từ thiết bị"), { target: { files: [file] } });

    await waitFor(() => expect(onChange).toHaveBeenCalledWith({ cover: { type: "custom", key: "" }, coverFile: file }));
  });

  test("rejects unsupported and mismatched MIME types", async () => {
    const onChange = vi.fn();
    render(<BookCoverStep draft={draft} onChange={onChange} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    const input = screen.getByLabelText("Chọn ảnh bìa từ thiết bị");

    fireEvent.change(input, { target: { files: [new File(["text"], "cover.txt", { type: "text/plain" })] } });
    expect(screen.getByRole("alert")).toHaveTextContent("chỉ hỗ trợ JPEG, PNG hoặc WebP");

    fireEvent.change(input, { target: { files: [pngFile("wrong.jpg", "image/jpeg")] } });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("MIME của ảnh bìa không khớp"));
    expect(onChange).not.toHaveBeenCalled();
  });

  test("rejects files larger than the backend byte limit", () => {
    const onChange = vi.fn();
    render(<BookCoverStep draft={draft} onChange={onChange} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    const oversized = pngFile("large.png", "image/png", MAX_COVER_BYTES);

    fireEvent.change(screen.getByLabelText("Chọn ảnh bìa từ thiết bị"), { target: { files: [oversized] } });

    expect(screen.getByRole("alert")).toHaveTextContent("không được vượt quá 5 MB");
    expect(onChange).not.toHaveBeenCalled();
  });

  test("asks for a new file when a custom-cover draft was restored", () => {
    render(<CoverHarness initialDraft={{ ...draft, cover: { type: "custom", key: "" } }} />);

    expect(screen.getByRole("tab", { name: "Tải ảnh của bạn" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(/Vui lòng chọn lại ảnh để tiếp tục/)).toBeInTheDocument();
  });

  test("falls back safely when a catalog image cannot load", async () => {
    render(<CoverHarness />);
    const torii = await screen.findByRole("radio", { name: /Cổng Torii hoàng hôn/ });
    const image = within(torii).getByRole("img", { name: "Ảnh bìa Cổng Torii hoàng hôn" });

    fireEvent.error(image);

    expect(within(torii).getByRole("img", { name: "Ảnh bìa Cổng Torii hoàng hôn" })).toBeInTheDocument();
  });
});
