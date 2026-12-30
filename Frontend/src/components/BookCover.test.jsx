import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import api from "../lib/api";
import BookCover from "./BookCover";

vi.mock("../lib/api", () => ({ default: { get: vi.fn() } }));

beforeEach(() => {
  api.get.mockReset();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:mock") });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
});

test("loads a private custom cover through the authenticated API client", async () => {
  const blob = new Blob(["cover"], { type: "image/png" });
  api.get.mockResolvedValue({ data: blob });

  render(<BookCover src="/api/books/7/cover/" requiresAuth alt="Bìa riêng" />);

  expect(api.get).toHaveBeenCalledWith("/api/books/7/cover/", { responseType: "blob" });
  await waitFor(() => expect(screen.getByRole("img", { name: "Bìa riêng" })).toHaveAttribute("src", "blob:mock"));
});

test("uses a public system asset without an API request", () => {
  render(<BookCover src="/assets/system.webp" alt="Bìa hệ thống" />);
  expect(screen.getByRole("img", { name: "Bìa hệ thống" })).toHaveAttribute("src", "/assets/system.webp");
  expect(api.get).not.toHaveBeenCalled();
});

test("serves the default cover through responsive WebP sources and lazy decoding", () => {
  const { container } = render(<BookCover />);

  expect(container.querySelector('source[type="image/webp"]')).toHaveAttribute(
    "srcset",
    expect.stringContaining("book_n2_vocabulary_cutout-480.webp"),
  );
  expect(screen.getByRole("img", { name: "Bìa Sách Từ Vựng N2" })).toHaveAttribute("loading", "lazy");
  expect(screen.getByRole("img", { name: "Bìa Sách Từ Vựng N2" })).toHaveAttribute("decoding", "async");
});

test("allows the above-the-fold cover to opt into eager, high-priority loading", () => {
  render(<BookCover priority />);

  const image = screen.getByRole("img", { name: "Bìa Sách Từ Vựng N2" });
  expect(image).toHaveAttribute("loading", "eager");
  expect(image).toHaveAttribute("fetchpriority", "high");
});
