import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "../../lib/api";
import { fetchBookCoverCatalog } from "../../lib/bookApi";
import CreateBookWizard from "./CreateBookWizard";
import {
  BOOK_DRAFT_STORAGE_KEY,
  INITIAL_BOOK_DRAFT,
  serializeBookDraft,
} from "./bookWizardState";

vi.mock("../../lib/bookApi", async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, fetchBookCoverCatalog: vi.fn() };
});

const CATALOG = [
  { key: "sakura_night_n2", label: "Sakura đêm N2" },
  { key: "fuji_sunrise", label: "Phú Sĩ bình minh" },
  { key: "torii_sunset", label: "Cổng Torii hoàng hôn" },
  { key: "washi_sakura", label: "Giấy Washi hoa anh đào" },
];

const originalCreateObjectURL = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
const originalRevokeObjectURL = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
let objectUrlNumber = 0;

function pngFile(name = "cover.png") {
  return new File([
    new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
  ], name, { type: "image/png" });
}

function actionBar() {
  return document.querySelector(".create-book-actions");
}

function renderWizard() {
  return render(
    <MemoryRouter initialEntries={["/books/create"]}>
      <Routes>
        <Route path="/books/create" element={<CreateBookWizard />} />
        <Route path="/" element={<p>Thư viện</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  localStorage.clear();
  objectUrlNumber = 0;
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => `blob:create-book-${++objectUrlNumber}`),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
  fetchBookCoverCatalog.mockResolvedValue(CATALOG);
  vi.spyOn(api, "get").mockResolvedValue({ data: [] });
  vi.spyOn(api, "post").mockResolvedValue({ data: { id: 99 } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  if (originalCreateObjectURL) Object.defineProperty(URL, "createObjectURL", originalCreateObjectURL);
  else delete URL.createObjectURL;
  if (originalRevokeObjectURL) Object.defineProperty(URL, "revokeObjectURL", originalRevokeObjectURL);
  else delete URL.revokeObjectURL;
});

describe("CreateBookWizard basic info", () => {
  test("shows the protected-flow header and step 1 of 4", () => {
    renderWizard();

    expect(screen.getByRole("heading", { name: "Tạo sách" })).toBeInTheDocument();
    expect(screen.getByText("Tạo sách từ các bộ thẻ flashcard của bạn")).toBeInTheDocument();
    expect(screen.getAllByText("Bước 1/4")).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Thông tin cơ bản" })).toBeInTheDocument();
    expect(screen.getByText("Chọn ảnh bìa")).toBeInTheDocument();
  });

  test("keeps the next action disabled for an empty name and shows blur errors", () => {
    renderWizard();

    const next = screen.getByRole("button", { name: "Tiếp tục" });
    expect(next).toBeDisabled();
    fireEvent.blur(screen.getByLabelText(/Tên sách/));
    fireEvent.blur(screen.getByRole("radio", { name: "Bảng chữ cái" }));
    expect(screen.getByText("Vui lòng nhập tên sách.")).toBeInTheDocument();
    expect(screen.getByText("Vui lòng chọn level.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Thông tin cơ bản" })).toBeInTheDocument();
  });

  test("selects exactly one stable level code at a time", () => {
    renderWizard();

    const levels = ["Bảng chữ cái", "N5", "N4", "N3", "N2", "N1"];
    levels.forEach((label) => {
      fireEvent.click(screen.getByRole("radio", { name: label }));
      expect(screen.getByRole("radio", { name: label })).toHaveAttribute("aria-checked", "true");
      expect(screen.getAllByRole("radio", { checked: true })).toHaveLength(1);
    });
  });

  test("limits the description to 200 characters and shows its counter", () => {
    renderWizard();
    const description = "x".repeat(240);
    const textarea = screen.getByLabelText(/Mô tả/);

    fireEvent.change(textarea, { target: { value: description } });

    expect(textarea).toHaveValue("x".repeat(200));
    expect(screen.getByText("200/200 ký tự")).toBeInTheDocument();
  });

  test("continues to step 2 without sending an API request", () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "   Sổ tay N3   " } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));

    expect(screen.getByRole("heading", { name: "Chọn ảnh bìa" })).toBeInTheDocument();
    expect(JSON.parse(sessionStorage.getItem(BOOK_DRAFT_STORAGE_KEY)).name).toBe("Sổ tay N3");
    expect(screen.getAllByText("Bước 2/4")).toHaveLength(2);
    expect(api.post).not.toHaveBeenCalled();
  });

  test("restores a system cover from the versioned draft", async () => {
    sessionStorage.setItem(BOOK_DRAFT_STORAGE_KEY, serializeBookDraft({
      ...INITIAL_BOOK_DRAFT,
      name: "Sổ tay N4",
      level: "n4",
      cover: { type: "system", key: "fuji_sunrise" },
    }, 2));

    renderWizard();

    expect(await screen.findByRole("radio", { name: /Phú Sĩ bình minh/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("article", { name: "Xem trước sách" })).toHaveTextContent("Sổ tay N4");
  });

  test("keeps the selected system cover when moving back to step 1 and forward again", async () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(await screen.findByRole("radio", { name: /Phú Sĩ bình minh/ }));

    fireEvent.click(within(actionBar()).getByRole("button", { name: "Quay lại" }));
    expect(screen.getByRole("heading", { name: "Thông tin cơ bản" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));

    expect(await screen.findByRole("radio", { name: /Phú Sĩ bình minh/ })).toHaveAttribute("aria-checked", "true");
  });

  test("keeps the cover when moving to step 3 and back without creating a book", async () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(await screen.findByRole("radio", { name: /Giấy Washi hoa anh đào/ }));
    fireEvent.click(within(actionBar()).getByRole("button", { name: "Tiếp tục" }));
    expect(screen.getByRole("heading", { name: "Chọn bộ flashcard" })).toBeInTheDocument();

    fireEvent.click(within(actionBar()).getByRole("button", { name: "Quay lại" }));

    expect(await screen.findByRole("radio", { name: /Giấy Washi hoa anh đào/ })).toHaveAttribute("aria-checked", "true");
    expect(api.post).not.toHaveBeenCalled();
  });

  test("keeps a custom file only in memory and cleans old object URLs", async () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    const input = screen.getByLabelText("Chọn ảnh bìa từ thiết bị");

    fireEvent.change(input, { target: { files: [pngFile("first.png")] } });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("img", { name: "Xem trước Ảnh bìa tùy chỉnh" })).toHaveAttribute("src", "blob:create-book-1");

    fireEvent.change(input, { target: { files: [pngFile("second.png")] } });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(2));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:create-book-1");

    await waitFor(() => expect(JSON.parse(sessionStorage.getItem(BOOK_DRAFT_STORAGE_KEY)).cover.type).toBe("custom"));
    const stored = sessionStorage.getItem(BOOK_DRAFT_STORAGE_KEY);
    expect(stored).not.toContain("blob:");
    expect(stored).not.toContain("second.png");
    expect(stored).not.toContain("base64");

    fireEvent.click(screen.getByRole("button", { name: "Xóa ảnh" }));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:create-book-2");
    expect(within(actionBar()).getByRole("button", { name: "Tiếp tục" })).toBeDisabled();
  });

  test("revokes the final custom preview URL when the wizard unmounts", async () => {
    const view = renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    fireEvent.change(screen.getByLabelText("Chọn ảnh bìa từ thiết bị"), { target: { files: [pngFile()] } });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledOnce());

    view.unmount();

    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:create-book-1");
  });

  test("keeps a custom preview alive across step 3 and revokes it when the draft is cancelled", async () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(screen.getByRole("tab", { name: "Tải ảnh của bạn" }));
    fireEvent.change(screen.getByLabelText("Chọn ảnh bìa từ thiết bị"), { target: { files: [pngFile()] } });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledOnce());

    fireEvent.click(within(actionBar()).getByRole("button", { name: "Tiếp tục" }));
    expect(screen.getByRole("heading", { name: "Chọn bộ flashcard" })).toBeInTheDocument();
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    fireEvent.click(within(actionBar()).getByRole("button", { name: "Quay lại" }));

    expect(screen.getByRole("img", { name: "Xem trước Ảnh bìa tùy chỉnh" })).toHaveAttribute("src", "blob:create-book-1");
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    fireEvent.click(within(actionBar()).getByRole("button", { name: "Quay lại" }));
    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));

    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:create-book-1");
    expect(screen.getByText("Thư viện")).toBeInTheDocument();
  });

  test("requires reselecting a custom file after reload and blocks continue", () => {
    sessionStorage.setItem(BOOK_DRAFT_STORAGE_KEY, serializeBookDraft({
      ...INITIAL_BOOK_DRAFT,
      name: "Sổ tay N3",
      level: "n3",
      cover: { type: "custom", key: "" },
      coverFile: pngFile(),
      coverPreviewUrl: "blob:must-not-persist",
    }, 2));

    renderWizard();

    expect(screen.getByText(/Vui lòng chọn lại ảnh để tiếp tục/)).toBeInTheDocument();
    expect(within(actionBar()).getByRole("button", { name: "Tiếp tục" })).toBeDisabled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  test("asks before cancelling a dirty draft and returns to the library", () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));

    expect(window.confirm).toHaveBeenCalledWith("Bạn có muốn hủy bản nháp tạo sách không?");
    expect(screen.getByText("Thư viện")).toBeInTheDocument();
    expect(sessionStorage.getItem(BOOK_DRAFT_STORAGE_KEY)).toBeNull();
  });

  test("restores text draft data without attempting to restore a file", () => {
    const draft = {
      ...INITIAL_BOOK_DRAFT,
      name: "Bản nháp N4",
      description: "Ôn tập chữ Kanji cơ bản",
      level: "n4",
    };
    sessionStorage.setItem(BOOK_DRAFT_STORAGE_KEY, serializeBookDraft(draft, 1));
    renderWizard();

    expect(screen.getByDisplayValue("Bản nháp N4")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Ôn tập chữ Kanji cơ bản")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "N4" })).toHaveAttribute("aria-checked", "true");
  });

  test("uses browser back to return from step 2 to step 1", () => {
    renderWizard();
    fireEvent.change(screen.getByLabelText(/Tên sách/), { target: { value: "Sổ tay N3" } });
    fireEvent.click(screen.getByRole("radio", { name: "N3" }));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.popState(window);

    expect(screen.getByRole("heading", { name: "Thông tin cơ bản" })).toBeInTheDocument();
  });

  test("keeps the bottom action bar sticky and safe-area aware", () => {
    const styles = readFileSync("src/components/create-book/CreateBookWizard.css", "utf8");

    expect(styles).toMatch(/\.create-book-actions\s*\{[\s\S]*?position:\s*sticky/);
    expect(styles).toContain("env(safe-area-inset-bottom)");
    expect(styles).toMatch(/\.create-book-level-list\s*\{[\s\S]*?overflow-x:\s*auto/);
    expect(styles).not.toMatch(/\.create-book-actions\s*\{[\s\S]*?position:\s*fixed/);
  });
});
