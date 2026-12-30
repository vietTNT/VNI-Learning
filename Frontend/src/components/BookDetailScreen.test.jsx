import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import BookDetailScreen from "./BookDetailScreen";
import api, { getDeduped } from "../lib/api";

const navigate = vi.fn();

vi.mock("../lib/api", () => ({ default: { get: vi.fn(), post: vi.fn() }, getDeduped: vi.fn() }));
vi.mock("react-router-dom", async () => ({
  ...(await vi.importActual("react-router-dom")),
  useNavigate: () => navigate,
}));

beforeEach(() => {
  navigate.mockClear();
  api.get.mockReset();
  api.post.mockReset();
});

test("loads only the first legacy-book page until the learner asks for more", async () => {
  getDeduped.mockImplementation((url, config = {}) => {
    const params = config.params || { page: 1 };
    return Promise.resolve({
      data: {
        results: [{ id: params.page || 1, title: `Bài ${params.page || 1}`, book_id: "n2-dung-mori", card_count: 4 }],
        next: (params.page || 1) === 1 ? "https://api.example.test/my-decks/?page=2" : null,
      },
    });
  });

  render(
    <MemoryRouter initialEntries={["/books/n2-dung-mori?source=library"]}>
      <Routes>
        <Route
          path="/books/:bookId"
          element={<BookDetailScreen account={{ is_n2_book_creator: true }} accountReady />}
        />
      </Routes>
    </MemoryRouter>,
  );

  const loadMoreButton = await screen.findByRole("button", { name: "Tải thêm bộ thẻ" });
  expect(getDeduped).toHaveBeenCalledWith("my-decks/", {
    params: { page: 1, page_size: 12, ordering: "created_at,id" },
  });

  fireEvent.click(loadMoreButton);

  await waitFor(() => expect(getDeduped).toHaveBeenCalledWith("my-decks/", {
    params: { page: 2, page_size: 12, ordering: "created_at,id" },
  }));
  expect(api.get).not.toHaveBeenCalled();
});

test("renders a public community book for a signed-out visitor and opens its deck read-only", async () => {
  api.get.mockImplementation((url) => {
    if (url === "community-books/21/") {
      return Promise.resolve({
        data: {
          id: 21,
          name: "Public book",
          description: "Shared lessons",
          is_public: true,
          deck_count: 1,
          total_card_count: 4,
          ordered_decks: [{ id: 9, title: "Lesson 1", card_count: 4 }],
          cover: { type: "system", key: "sakura_night_n2" },
        },
      });
    }
    return Promise.resolve({ data: { id: 9, title: "Lesson 1", cards: [] } });
  });

  render(
    <MemoryRouter initialEntries={["/books/21?source=community"]}>
      <Routes>
        <Route path="/books/:bookId" element={<BookDetailScreen isLoggedIn={false} />} />
      </Routes>
    </MemoryRouter>,
  );

  const deckButton = await screen.findByRole("button", { name: /Mở Lesson 1/i });
  fireEvent.click(deckButton);

  expect(api.get).not.toHaveBeenCalledWith("decks/9/");
  expect(navigate).toHaveBeenCalledWith("/community/decks/9", {
    state: {
      returnTo: "/books/21?source=community",
    },
  });
});

test("lets the book owner publish a private book", async () => {
  api.get.mockResolvedValue({
    data: {
      id: 21,
      name: "My book",
      is_public: false,
      ordered_decks: [],
      cover: { type: "system", key: "sakura_night_n2" },
    },
  });
  api.post.mockResolvedValue({ data: { is_public: true } });

  render(
    <MemoryRouter initialEntries={["/books/21?source=library"]}>
      <Routes>
        <Route path="/books/:bookId" element={<BookDetailScreen isLoggedIn accountReady />} />
      </Routes>
    </MemoryRouter>,
  );

  const toggle = await screen.findByRole("button", { name: /Công khai sách/i });
  fireEvent.click(toggle);

  await waitFor(() => expect(api.post).toHaveBeenCalledWith("books/21/toggle-public/"));
  expect(await screen.findByRole("button", { name: /Ẩn sách khỏi cộng đồng/i })).toBeInTheDocument();
});
