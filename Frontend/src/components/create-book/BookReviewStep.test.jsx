import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import BookReviewStep from "./BookReviewStep";

test("summarizes book metadata and selected deck order", () => {
  render(<BookReviewStep draft={{ name: "Sổ tay N3", level: "n3", cover: { type: "system", key: "sakura_night_n2" }, coverFile: null, deckIds: [2, 1] }} decks={[{ id: 1, title: "Bài 1" }, { id: 2, title: "Bài 2" }]} />);
  expect(screen.getByRole("heading", { name: "Xác nhận và tạo sách" })).toBeInTheDocument();
  expect(screen.getByText("Sổ tay N3")).toBeInTheDocument();
  expect(screen.getByText("Bài 2")).toBeInTheDocument();
  expect(screen.getByText("Bài 1")).toBeInTheDocument();
});
