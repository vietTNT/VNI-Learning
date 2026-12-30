import React, { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import api from "../lib/api";
import {
  appendPageResults,
  collectionPageParams,
  getPagePayload,
  levelFilterValue,
  nextPageNumber,
} from "../lib/books";
import useDebouncedValue from "../lib/useDebouncedValue";
import BookCollectionScreen from "./BookCollectionScreen";

export default function Community() {
  const [level, setLevel] = useState("N2");
  const [searchQuery, setSearchQuery] = useState("");
  const { search: locationSearch } = useLocation();
  const navigate = useNavigate();
  const debouncedSearch = useDebouncedValue(searchQuery.trim());
  const apiLevel = levelFilterValue(level);
  const collectionView = new URLSearchParams(locationSearch).get("view");

  const initialParams = collectionPageParams({
    page: 1,
    level: apiLevel,
    search: debouncedSearch,
  });
  const cachedBooksRaw = api.peekCommunityCollectionCache?.("community-books/", initialParams) || null;
  const cachedDecksRaw = api.peekCommunityCollectionCache?.("community-decks/", initialParams) || null;
  const cachedBooksPayload = cachedBooksRaw ? getPagePayload({ data: cachedBooksRaw }) : null;
  const cachedDecksPayload = cachedDecksRaw ? getPagePayload({ data: cachedDecksRaw }) : null;

  const [decks, setDecks] = useState(cachedDecksPayload?.results || []);
  const [books, setBooks] = useState(cachedBooksPayload?.results || []);
  const [next, setNext] = useState(cachedDecksPayload?.next || null);
  const [bookNext, setBookNext] = useState(cachedBooksPayload?.next || null);
  const [page, setPage] = useState(1);
  const [bookPage, setBookPage] = useState(1);
  const [loading, setLoading] = useState(!cachedBooksPayload || !cachedDecksPayload);
  const [loadingMore, setLoadingMore] = useState(false);
  const requestIdRef = useRef(0);

  useEffect(() => {
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;

    const params = collectionPageParams({
      page: 1,
      level: apiLevel,
      search: debouncedSearch,
    });

    const cBooks = api.peekCommunityCollectionCache?.("community-books/", params) || null;
    const cDecks = api.peekCommunityCollectionCache?.("community-decks/", params) || null;
    const hasBothCached = Boolean(cBooks && cDecks);

    if (!hasBothCached) {
      setLoading(true);
    }

    Promise.all([
      api.get("community-books/", { params }),
      api.get("community-decks/", { params }),
    ])
      .then(([bookResponse, deckResponse]) => {
        if (requestId !== requestIdRef.current) return;
        const bPayload = getPagePayload(bookResponse);
        const dPayload = getPagePayload(deckResponse);

        setBooks(bPayload.results);
        setBookNext(bPayload.next);
        setBookPage(1);

        setDecks(dPayload.results);
        setNext(dPayload.next);
        setPage(1);
      })
      .catch((error) => {
        if (requestId === requestIdRef.current) {
          console.error("Không thể tải cộng đồng", error);
        }
      })
      .finally(() => {
        if (requestId === requestIdRef.current) {
          setLoading(false);
        }
      });
  }, [apiLevel, debouncedSearch]);

  const loadMore = async () => {
    if (loadingMore) return;
    const nextPage = nextPageNumber(next, page);
    if (!nextPage) return;
    const requestId = requestIdRef.current;
    setLoadingMore(true);
    try {
      const response = await api.get("community-decks/", {
        params: collectionPageParams({
          page: nextPage,
          level: apiLevel,
          search: debouncedSearch,
        }),
      });
      if (requestId !== requestIdRef.current) return;
      const payload = getPagePayload(response);
      setDecks((current) => appendPageResults(current, payload.results));
      setNext(payload.next);
      setPage(nextPage);
    } catch (error) {
      if (requestId === requestIdRef.current) {
        console.error("Không thể tải thêm cộng đồng", error);
      }
    } finally {
      if (requestId === requestIdRef.current) setLoadingMore(false);
    }
  };

  const loadMoreBooks = async () => {
    if (loadingMore) return;
    const nextBookPage = nextPageNumber(bookNext, bookPage);
    if (!nextBookPage) return;
    const requestId = requestIdRef.current;
    setLoadingMore(true);
    try {
      const response = await api.get("community-books/", {
        params: collectionPageParams({
          page: nextBookPage,
          level: apiLevel,
          search: debouncedSearch,
        }),
      });
      if (requestId !== requestIdRef.current) return;
      const payload = getPagePayload(response);
      setBooks((current) => appendPageResults(current, payload.results));
      setBookNext(payload.next);
      setBookPage(nextBookPage);
    } catch (error) {
      if (requestId === requestIdRef.current) {
        console.error("Community books pagination failed", error);
      }
    } finally {
      if (requestId === requestIdRef.current) setLoadingMore(false);
    }
  };

  const handleLoadMore = () => {
    void Promise.all([loadMore(), loadMoreBooks()]);
  };

  return (
    <BookCollectionScreen
      source="community"
      collectionView={collectionView}
      books={books}
      decks={decks}
      loading={loading}
      loadingMore={loadingMore}
      hasMore={Boolean(next || bookNext)}
      onLoadMore={handleLoadMore}
      level={level}
      searchQuery={searchQuery}
      onLevelChange={setLevel}
      onSearchChange={setSearchQuery}
      title="Cộng đồng học tập"
      description="Khám phá các bộ thẻ được gom theo sách để học dễ hơn"
      onCreate={() => navigate("/create")}
    />
  );
}
