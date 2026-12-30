import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import api from "../../lib/api";
import BookDeckStep from "./BookDeckStep";

vi.mock("../../lib/api", () => ({ default: { get: vi.fn(() => Promise.resolve({ data: { results: [
  { id: 7, name: "Từ vựng N3", level: "n3", card_count: 20 },
  { id: 8, title: "Ngữ pháp N3", level: "n3", card_count: 10 },
] } })) } }));

describe("BookDeckStep", () => {
  test("loads owned decks and keeps selection order", async () => {
    const onChange = vi.fn();
    render(<BookDeckStep draft={{ deckIds: [] }} errors={{}} onChange={onChange} />);
    expect(await screen.findByText("Từ vựng N3")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Từ vựng N3/ }));
    expect(onChange).toHaveBeenCalledWith({ deckIds: [7] });
    expect(api.get).toHaveBeenCalledWith("my-decks/", { params: { page: 1, page_size: 12 } });
  });

  test("shows validation error when no deck is selected", async () => {
    render(<BookDeckStep draft={{ deckIds: [] }} errors={{ deckIds: "Chọn ít nhất một bộ." }} onChange={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Chọn ít nhất một bộ."));
  });
});
