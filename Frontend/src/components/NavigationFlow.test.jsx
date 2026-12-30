import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import CreateDeck from "./CreateDeck";
import LearnSetup from "./LearnSetup";
import TestSetup from "./TestSetup";
import TestResults from "./TestResults";
import CommunityDeckScreen from "./CommunityDeckScreen";
import BookDetailScreen from "./BookDetailScreen";
import api from "../lib/api";

const navigate = vi.fn();

vi.mock("../lib/api", () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
  getDeduped: vi.fn(),
}));

vi.mock("react-router-dom", async () => ({
  ...(await vi.importActual("react-router-dom")),
  useNavigate: () => navigate,
}));

vi.mock("./ui/carousel", () => ({
  Carousel: ({ children }) => <div>{children}</div>,
  CarouselContent: ({ children }) => <div>{children}</div>,
  CarouselItem: ({ children }) => <div>{children}</div>,
  CarouselNext: () => null,
  CarouselPrevious: () => null,
}));

beforeEach(() => {
  navigate.mockClear();
  api.get.mockReset();
  api.post.mockReset();
});

const sampleDeck = {
  id: 101,
  title: "Từ Vựng N2 (1.1)",
  front_lang: "Japanese",
  back_lang: "Vietnamese",
  level: "n2",
  cards: [
    { id: 1, front_content: "引く", back_content: "Kéo, rút", reading: "ひく" },
  ],
};

describe("Navigation & ReturnTo State Preservation Flow", () => {
  test("CreateDeck displays 'Quay lại Sách' and passes returnTo when switching to Learn and Test", () => {
    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/study",
            state: {
              deck: sampleDeck,
              returnTo: "/books/n2-dung-mori?source=library",
            },
          },
        ]}
      >
        <CreateDeck />
      </MemoryRouter>,
    );

    const backButton = screen.getByRole("button", { name: /Quay lại Sách/i });
    expect(backButton).toBeInTheDocument();

    // Click on "Học" tab
    const learnTab = screen.getByRole("button", { name: "Học" });
    fireEvent.click(learnTab);

    expect(navigate).toHaveBeenCalledWith("/decks/101/learn", {
      state: {
        deck: sampleDeck,
        returnTo: "/books/n2-dung-mori?source=library",
        readOnly: false,
      },
    });

    // Click on "Kiểm tra" tab
    const testTab = screen.getByRole("button", { name: "Kiểm tra" });
    fireEvent.click(testTab);

    expect(navigate).toHaveBeenCalledWith("/decks/101/test", {
      state: {
        deck: sampleDeck,
        returnTo: "/books/n2-dung-mori?source=library",
        readOnly: false,
      },
    });
  });

  test("LearnSetup preserves returnTo when clicking 'Quay lại bộ thẻ'", async () => {
    api.get.mockImplementation((url) => {
      if (url === "decks/101/") return Promise.resolve({ data: sampleDeck });
      if (url === "decks/101/progress/") return Promise.resolve({ data: { cards: {} } });
      if (url === "decks/101/learn-sessions/") return Promise.resolve({ data: null });
      return Promise.resolve({ data: {} });
    });

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/decks/101/learn",
            state: {
              deck: sampleDeck,
              returnTo: "/books/n2-dung-mori?source=library",
              readOnly: false,
            },
          },
        ]}
      >
        <Routes>
          <Route path="/decks/:deckId/learn" element={<LearnSetup />} />
        </Routes>
      </MemoryRouter>,
    );

    const backButton = await screen.findByRole("button", { name: /Quay lại bộ thẻ/i });
    fireEvent.click(backButton);

    expect(navigate).toHaveBeenCalledWith("/study", {
      state: {
        deck: sampleDeck,
        returnTo: "/books/n2-dung-mori?source=library",
        readOnly: false,
      },
    });
  });

  test("TestSetup preserves returnTo when clicking 'Quay lại bộ thẻ'", async () => {
    api.get.mockImplementation((url) => {
      if (url === "decks/101/") return Promise.resolve({ data: sampleDeck });
      if (url === "decks/101/progress/") return Promise.resolve({ data: { cards: {} } });
      if (url === "decks/101/test-sessions/") return Promise.resolve({ data: {} });
      return Promise.resolve({ data: {} });
    });

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/decks/101/test",
            state: {
              deck: sampleDeck,
              returnTo: "/books/n2-dung-mori?source=library",
              readOnly: false,
            },
          },
        ]}
      >
        <Routes>
          <Route path="/decks/:deckId/test" element={<TestSetup />} />
        </Routes>
      </MemoryRouter>,
    );

    const backButton = await screen.findByRole("button", { name: /Quay lại bộ thẻ/i });
    fireEvent.click(backButton);

    expect(navigate).toHaveBeenCalledWith("/study", {
      state: {
        deck: sampleDeck,
        returnTo: "/books/n2-dung-mori?source=library",
        readOnly: false,
      },
    });
  });

  test("TestResults passes deck and returnTo when clicking 'Quay lại Deck'", async () => {
    api.get.mockImplementation((url) => {
      if (url === "test-sessions/505/results/") {
        return Promise.resolve({
          data: {
            score: 100,
            actual_question_count: 1,
            correct_count: 1,
            incorrect_count: 0,
            unanswered_count: 0,
            deck_title: "Từ Vựng N2 (1.1)",
            questions: [],
            by_type: {},
          },
        });
      }
      return Promise.resolve({ data: {} });
    });

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/decks/101/test/session/505/results",
            state: {
              deck: sampleDeck,
              returnTo: "/books/n2-dung-mori?source=library",
            },
          },
        ]}
      >
        <Routes>
          <Route path="/decks/:deckId/test/session/:sessionId/results" element={<TestResults />} />
        </Routes>
      </MemoryRouter>,
    );

    const backDeckButton = await screen.findByRole("button", { name: /Quay lại Deck/i });
    fireEvent.click(backDeckButton);

    expect(navigate).toHaveBeenCalledWith("/study", {
      state: {
        deck: sampleDeck,
        returnTo: "/books/n2-dung-mori?source=library",
        readOnly: false,
      },
    });
  });

  test("BookDetailScreen in community mode preserves returnTo to the book", async () => {
    api.get.mockImplementation((url) => {
      if (url === "community-books/21/") {
        return Promise.resolve({
          data: {
            id: 21,
            name: "Sách N2 Cộng Đồng",
            description: "Mô tả sách",
            is_public: true,
            ordered_decks: [{ id: 101, title: "Bài 1", card_count: 5 }],
            cover: { type: "system", key: "sakura_night_n2" },
          },
        });
      }
      return Promise.resolve({ data: {} });
    });

    render(
      <MemoryRouter initialEntries={["/books/21?source=community"]}>
        <Routes>
          <Route path="/books/:bookId" element={<BookDetailScreen isLoggedIn={false} />} />
        </Routes>
      </MemoryRouter>,
    );

    const deckButton = await screen.findByRole("button", { name: /Mở Bài 1/i });
    fireEvent.click(deckButton);

    expect(navigate).toHaveBeenCalledWith("/community/decks/101", {
      state: {
        returnTo: "/books/21?source=community",
      },
    });
  });

  test("CommunityDeckScreen uses returnTo from location.state", async () => {
    api.get.mockResolvedValue({ data: sampleDeck });

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/community/decks/101",
            state: {
              returnTo: "/books/21?source=community",
            },
          },
        ]}
      >
        <Routes>
          <Route path="/community/decks/:deckId" element={<CommunityDeckScreen />} />
        </Routes>
      </MemoryRouter>,
    );

    const backButton = await screen.findByRole("button", { name: /Quay lại Sách/i });
    expect(backButton).toBeInTheDocument();
    fireEvent.click(backButton);

    expect(navigate).toHaveBeenCalledWith("/books/21?source=community", { replace: true });
  });
});
