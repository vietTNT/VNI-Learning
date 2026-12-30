import { expect, test, vi } from "vitest";
import api from "./api";
import { createBook, fetchBookCoverCatalog } from "./bookApi";

vi.mock("./api", () => ({ default: { get: vi.fn(), post: vi.fn() } }));

test("loads the authenticated system-cover catalog", async () => {
  const results = [{ key: "sakura_night_n2", label: "Sakura đêm N2" }];
  api.get.mockResolvedValue({ data: { results } });

  await expect(fetchBookCoverCatalog()).resolves.toEqual(results);
  expect(api.get).toHaveBeenCalledWith("book-covers/");
});

test("creates system-cover book with JSON payload", async () => {
  api.post.mockResolvedValue({ data: { id: 12 } });
  const result = await createBook({ name: " Sách ", description: " Mô tả ", level: "n3", cover: { type: "system", key: "fuji_sunrise" }, coverFile: null, deckIds: [4, 5] });
  expect(api.post).toHaveBeenCalledWith("books/", { name: "Sách", description: "Mô tả", level: "n3", cover: { type: "system", key: "fuji_sunrise" }, deck_ids: [4, 5] });
  expect(result).toEqual({ id: 12 });
});

test("uses multipart payload for a custom cover", async () => {
  api.post.mockResolvedValue({ data: { id: 13 } });
  const file = new File(["image"], "cover.png", { type: "image/png" });
  await createBook({ name: "Sách", description: "", level: "n3", cover: { type: "custom", key: "" }, coverFile: file, deckIds: [4] });
  const [, formData] = api.post.mock.calls.at(-1);
  expect(formData).toBeInstanceOf(FormData);
  expect(formData.get("name")).toBe("Sách");
  expect(formData.get("deck_ids")).toBe(JSON.stringify([4]));
  expect(formData.get("cover_file")).toBe(file);
});
