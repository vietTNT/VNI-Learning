import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import api from "../lib/api";
import CommunityDeckScreen from "./CommunityDeckScreen";

vi.mock("../lib/api", () => ({ default: { get: vi.fn() } }));
vi.mock("./ui/carousel", () => ({
  Carousel: ({ children }) => <div>{children}</div>,
  CarouselContent: ({ children }) => <div>{children}</div>,
  CarouselItem: ({ children }) => <div>{children}</div>,
  CarouselNext: () => null,
  CarouselPrevious: () => null,
}));

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({
    data: {
      id: 9,
      title: "Public flashcards",
      front_lang: "English",
      back_lang: "Vietnamese",
      is_public: true,
      cards: [{ id: 1, front_content: "Hello", back_content: "Xin chào" }],
    },
  });
});

test("loads a public deck into read-only community study mode", async () => {
  render(
    <MemoryRouter initialEntries={["/community/decks/9"]}>
      <Routes>
        <Route path="/community/decks/:deckId" element={<CommunityDeckScreen />} />
      </Routes>
    </MemoryRouter>,
  );

  expect(await screen.findByRole("heading", { name: "Public flashcards" })).toBeInTheDocument();
  expect(api.get).toHaveBeenCalledWith("decks/9/");
  expect(screen.getByRole("button", { name: "Quay lại Cộng đồng" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Công khai bộ flashcard/i })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("button", { name: /Chỉnh sửa/i })).not.toBeInTheDocument());
});
