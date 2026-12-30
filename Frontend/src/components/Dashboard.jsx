import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api, { getDeduped } from "../lib/api";
import {
  appendPageResults,
  collectionPageParams,
  getPagePayload,
  isN2BookCreator,
  levelFilterValue,
  nextPageNumber,
} from "../lib/books";
import useDebouncedValue from "../lib/useDebouncedValue";
import BookCollectionScreen from "./BookCollectionScreen";

export default function Dashboard({ account }) {
  const [decks, setDecks] = useState([]);
  const [books, setBooks] = useState([]);
  const [deckNext, setDeckNext] = useState(null);
  const [bookNext, setBookNext] = useState(null);
  const [deckPage, setDeckPage] = useState(1);
  const [bookPage, setBookPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [visibilityUpdatingKey, setVisibilityUpdatingKey] = useState(null);
  const [level, setLevel] = useState("Tất cả");
  const [searchQuery, setSearchQuery] = useState("");
  const requestIdRef = useRef(0);
  const navigate = useNavigate();
  const debouncedSearch = useDebouncedValue(searchQuery.trim());
  const apiLevel = levelFilterValue(level);

  useEffect(() => {
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    const params = collectionPageParams({
      page: 1,
      level: apiLevel,
      search: debouncedSearch,
    });
    setLoading(true);
    Promise.all([
      getDeduped("my-decks/", { params }),
      getDeduped("books/", { params }),
    ])
      .then(([deckResponse, bookResponse]) => {
        if (requestId !== requestIdRef.current) return;
        const deckPayload = getPagePayload(deckResponse);
        const bookPayload = getPagePayload(bookResponse);
        setDecks(deckPayload.results);
        setBooks(bookPayload.results);
        setDeckNext(deckPayload.next);
        setBookNext(bookPayload.next);
        setDeckPage(1);
        setBookPage(1);
      })
      .catch((error) => {
        if (requestId === requestIdRef.current) {
          console.error("Không thể tải thư viện", error);
        }
      })
      .finally(() => {
        if (requestId === requestIdRef.current) setLoading(false);
      });
  }, [apiLevel, debouncedSearch]);

  const loadMore = async () => {
    if (loadingMore) return;
    const nextDeckPage = nextPageNumber(deckNext, deckPage);
    const nextBookPage = nextPageNumber(bookNext, bookPage);
    if (!nextDeckPage && !nextBookPage) return;
    const requestId = requestIdRef.current;
    const filters = { level: apiLevel, search: debouncedSearch };
    setLoadingMore(true);
    try {
      const [deckResponse, bookResponse] = await Promise.all([
        nextDeckPage
          ? getDeduped("my-decks/", {
              params: collectionPageParams({ page: nextDeckPage, ...filters }),
            })
          : Promise.resolve(null),
        nextBookPage
          ? getDeduped("books/", {
              params: collectionPageParams({ page: nextBookPage, ...filters }),
            })
          : Promise.resolve(null),
      ]);
      if (requestId !== requestIdRef.current) return;
      if (deckResponse) {
        const payload = getPagePayload(deckResponse);
        setDecks((current) => appendPageResults(current, payload.results));
        setDeckNext(payload.next);
        setDeckPage(nextDeckPage);
      }
      if (bookResponse) {
        const payload = getPagePayload(bookResponse);
        setBooks((current) => appendPageResults(current, payload.results));
        setBookNext(payload.next);
        setBookPage(nextBookPage);
      }
    } catch (error) {
      if (requestId === requestIdRef.current) {
        console.error("Không thể tải thêm thư viện", error);
      }
    } finally {
      if (requestId === requestIdRef.current) setLoadingMore(false);
    }
  };

  const toggleVisibility = async (type, id) => {
    const updateKey = `${type}:${id}`;
    setVisibilityUpdatingKey(updateKey);
    try {
      const endpoint =
        type === "book"
          ? `books/${id}/toggle-public/`
          : `deck/${id}/toggle-public/`;
      const response = await api.post(endpoint);
      const isPublic = Boolean(response.data?.is_public);
      if (type === "book") {
        setBooks((current) =>
          current.map((item) =>
            String(item.id) === String(id)
              ? { ...item, is_public: isPublic }
              : item,
          ),
        );
      } else {
        setDecks((current) =>
          current.map((item) =>
            String(item.id) === String(id)
              ? { ...item, is_public: isPublic }
              : item,
          ),
        );
      }
    } catch (error) {
      console.error("Không thể cập nhật trạng thái chia sẻ", error);
      window.alert("Không thể cập nhật trạng thái public/private.");
    } finally {
      setVisibilityUpdatingKey(null);
    }
  };

  const toggleLegacyBookVisibility = async (legacyBook) => {
    const bookDecks = Array.isArray(legacyBook?.decks)
      ? legacyBook.decks
      : [];
    if (!bookDecks.length) return;

    const nextIsPublic = !bookDecks.every((deck) => Boolean(deck.is_public));
    setVisibilityUpdatingKey(`legacy-book:${legacyBook.id}`);
    try {
      const response = await api.post("decks/bulk-public/", {
        book_id: legacyBook.id,
        is_public: nextIsPublic,
      });
      const confirmedIsPublic = Boolean(response.data?.is_public);
      const deckIds = new Set(bookDecks.map((deck) => String(deck.id)));
      setDecks((current) =>
        current.map((deck) =>
          deckIds.has(String(deck.id))
            ? { ...deck, is_public: confirmedIsPublic }
            : deck,
        ),
      );
    } catch (error) {
      console.error("Không thể cập nhật trạng thái chia sẻ của sách", error);
      window.alert("Không thể cập nhật trạng thái public/private của sách.");
    } finally {
      setVisibilityUpdatingKey(null);
    }
  };

  return (
    <BookCollectionScreen
      source="library"
      books={books}
      decks={decks}
      loading={loading}
      loadingMore={loadingMore}
      hasMore={Boolean(deckNext || bookNext)}
      onLoadMore={loadMore}
      level={level}
      searchQuery={searchQuery}
      onLevelChange={setLevel}
      onSearchChange={setSearchQuery}
      visibilityUpdatingKey={visibilityUpdatingKey}
      onToggleBookPublic={(bookId) => toggleVisibility("book", bookId)}
      onToggleLegacyBookPublic={toggleLegacyBookVisibility}
      onToggleDeckPublic={(deckId) => toggleVisibility("deck", deckId)}
      title="Thư viện của tôi"
      onCreate={() => navigate("/books/create")}
      canViewBook={isN2BookCreator(account)}
    />
  );
}
