import React, { useEffect, useMemo, useState } from "react";
import {
  FaArrowLeft,
  FaBookOpen,
  FaChevronRight,
  FaGraduationCap,
  FaGlobe,
  FaRegBookmark,
} from "react-icons/fa";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import api, { getDeduped } from "../lib/api";
import {
  createN2DungMoriBook,
  deckLearningStatus,
  isN2BookCreator,
  appendPageResults,
  collectionPageParams,
  getPagePayload,
  nextPageNumber,
  statusLabel,
  bookDetailPath,
} from "../lib/books";
import BookCover from "./BookCover";
import { bookCoverPresentation } from "./create-book/bookCoverOptions";

const FILTERS = [
  ["all", "Tất cả"],
  ["not-started", "Chưa học"],
  ["learning", "Đang học"],
  ["completed", "Đã học"],
];

const legacyBookPageParams = (page) =>
  collectionPageParams({ page, ordering: "created_at,id" });

export default function BookDetailScreen({
  account,
  accountReady = false,
  isLoggedIn = true,
}) {
  const { bookId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const source =
    new URLSearchParams(location.search).get("source") === "community"
      ? "community"
      : "library";
  const [decks, setDecks] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [next, setNext] = useState(null);
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState("all");
  const [createdBook, setCreatedBook] = useState(null);
  const isLegacyBook = bookId === "n2-dung-mori";
  const canViewLibraryBook = source === "community" || (isLegacyBook ? isN2BookCreator(account) : isLoggedIn);

  useEffect(() => {
    if (source === "library" && accountReady && !canViewLibraryBook) {
      navigate("/", { replace: true });
    }
  }, [accountReady, canViewLibraryBook, navigate, source]);

  useEffect(() => {
    if (!isLegacyBook || !canViewLibraryBook) return;
    let active = true;
    const endpoint = source === "community" ? "community-decks/" : "my-decks/";
    const requestPage = (requestedPage) =>
      source === "library"
        ? getDeduped(endpoint, { params: legacyBookPageParams(requestedPage) })
        : api.get(endpoint, { params: legacyBookPageParams(requestedPage) });
    requestPage(1)
      .then((response) => {
        if (!active) return;
        const payload = getPagePayload(response);
        setDecks(payload.results);
        setNext(payload.next);
        setPage(1);
      })
      .catch((error) => {
        console.error("Không thể tải sách", error);
        if (active) {
          setDecks([]);
          setNext(null);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [bookId, source, canViewLibraryBook, isLegacyBook]);

  const loadMore = async () => {
    if (loadingMore) return;
    const nextPage = nextPageNumber(next, page);
    if (!nextPage) return;
    const endpoint = source === "community" ? "community-decks/" : "my-decks/";
    setLoadingMore(true);
    try {
      const response = source === "library"
        ? await getDeduped(endpoint, { params: legacyBookPageParams(nextPage) })
        : await api.get(endpoint, { params: legacyBookPageParams(nextPage) });
      const payload = getPagePayload(response);
      setDecks((current) => appendPageResults(current, payload.results));
      setNext(payload.next);
      setPage(nextPage);
    } catch (error) {
      console.error("Không thể tải thêm sách", error);
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    if (isLegacyBook || (source !== "community" && !isLoggedIn)) return;
    let active = true;
    const endpoint = source === "community"
      ? `community-books/${bookId}/`
      : `books/${bookId}/`;
    api.get(endpoint)
      .then((response) => { if (active) setCreatedBook(response.data); })
      .catch(() => { if (active) setCreatedBook(null); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [bookId, isLegacyBook, isLoggedIn, source]);

  const book = useMemo(() => createN2DungMoriBook(decks), [decks]);
  const visibleDecks =
    filter === "all"
      ? book.decks
      : book.decks.filter((deck) => deckLearningStatus(deck) === filter);
  const continueDeck =
    book.decks.find((deck) => deckLearningStatus(deck) === "learning") ||
    book.decks.find((deck) => deckLearningStatus(deck) === "not-started");
  const openDeck = async (deck) => {
    const bookReturnPath = isLegacyBook
      ? bookDetailPath(source)
      : `/books/${bookId}?source=${source}`;
    if (source === "community") {
      navigate(`/community/decks/${deck.id}`, {
        state: {
          returnTo: bookReturnPath,
        },
      });
      return;
    }
    try {
      const response = await api.get(`decks/${deck.id}/`);
      navigate("/study", {
        state: {
          deck: response.data,
          returnTo: bookReturnPath,
          ...(source === "community" ? { readOnly: true } : {}),
        },
      });
    } catch {
      alert("Không thể tải bộ thẻ.");
    }
  };

  const toggleBookPublic = async () => {
    if (!createdBook || source !== "library") return;
    try {
      const response = await api.post(`books/${createdBook.id}/toggle-public/`);
      setCreatedBook((current) => ({ ...current, is_public: response.data.is_public }));
    } catch {
      alert("Không thể cập nhật trạng thái công khai của sách.");
    }
  };

  if (!isLegacyBook) {
    if ((source !== "community" && !isLoggedIn) || loading) return <main className="book-detail-page"><p className="book-state" role="status">{loading ? "Đang tải sách…" : "Vui lòng đăng nhập để xem sách."}</p></main>;
    if (!createdBook) return <main className="book-detail-page"><p className="book-state">Không tìm thấy sách.</p></main>;
    const createdDecks = createdBook.ordered_decks || [];
    const cover = bookCoverPresentation(createdBook);
    return (
      <main className="book-detail-page">
        <div className="book-detail-shell">
          <header className="book-detail-header">
            <button type="button" className="book-back-button" onClick={() => navigate(source === "community" ? "/community" : "/")} aria-label="Quay lại"><FaArrowLeft aria-hidden="true" /></button>
            <div>
              <h1>{createdBook.name}</h1>
              <p>{createdBook.description}</p>
            </div>
          </header>
          <section className="book-hero-card">
            <BookCover compact priority src={cover.src} requiresAuth={cover.requiresAuth} alt={`Bìa ${createdBook.name}`} />
            <div className="book-hero-content">
              <p><strong>{createdBook.deck_count ?? createdDecks.length}</strong> bộ flashcard · <strong>{createdBook.total_card_count ?? 0}</strong> thẻ</p>
              <div className="book-tip"><span>🌸</span> Học theo thứ tự các chương trong sách</div>
              {source === "library" && (
                <button
                  type="button"
                  className="book-public-toggle"
                  onClick={toggleBookPublic}
                  aria-pressed={Boolean(createdBook.is_public)}
                  aria-label={createdBook.is_public ? "Ẩn sách khỏi cộng đồng" : "Công khai sách"}
                >
                  <FaGlobe aria-hidden="true" />
                  {createdBook.is_public ? "Đang công khai" : "Công khai sách"}
                </button>
              )}
            </div>
          </section>
          <section className="book-deck-section" aria-labelledby="created-book-decks-heading"><div className="book-detail-section-heading"><h2 id="created-book-decks-heading">Các bộ thẻ trong sách</h2></div><div className="book-deck-list">{createdDecks.map((deck, index) => <button type="button" className="book-deck-item" key={`${createdBook.id}-${deck.id}`} onClick={() => openDeck(deck)} aria-label={`Mở ${deck.title || deck.name}`}><span className="book-deck-order">{index + 1}</span><span className="book-deck-copy"><strong>Bài {index + 1} – {deck.title || deck.name}</strong><small>{deck.card_count ?? 0} thẻ</small></span><span className="book-deck-icon"><FaGraduationCap aria-hidden="true" /></span><span className="book-deck-chevron"><FaChevronRight aria-hidden="true" /></span></button>)}</div></section>
        </div>
      </main>
    );
  }

  if (bookId !== "n2-dung-mori")
    return (
      <main className="book-detail-page">
        <p className="book-state">Không tìm thấy sách.</p>
      </main>
    );
  if (!isLoggedIn || (source === "library" && !accountReady)) {
    return (
      <main className="book-detail-page">
        <p className="book-state">Đang tải thư viện…</p>
      </main>
    );
  }
  if (!canViewLibraryBook) return null;

  return (
    <main className="book-detail-page">
      <div className="book-detail-shell">
        <header className="book-detail-header">
          <button
            type="button"
            className="book-back-button"
            onClick={() =>
              navigate(source === "community" ? "/community" : "/")
            }
            aria-label="Quay lại"
          >
            <FaArrowLeft aria-hidden="true" />
          </button>
          <div>
            <h1>{book.title}</h1>
          </div>
        </header>

        <section className="book-hero-card">
          <BookCover compact priority />
          <div className="book-hero-content">
            <p>
              Đã học{" "}
              <strong>
                {book.progressSummary.completedDecks}/{book.totalDecks}
              </strong>{" "}
              bộ
            </p>
            <div className="book-hero-progress">
              <i style={{ width: `${book.progressSummary.percent}%` }} />
            </div>
            {continueDeck && (
              <button
                type="button"
                className="book-continue-button"
                onClick={() => openDeck(continueDeck)}
              >
                <FaGraduationCap aria-hidden="true" />{" "}
                {deckLearningStatus(continueDeck) === "learning"
                  ? `Tiếp tục học từ Bài ${book.decks.indexOf(continueDeck) + 1}`
                  : "Bắt đầu học từ Bài 1"}
                <FaChevronRight aria-hidden="true" />
              </button>
            )}
          </div>
        </section>

        <div className="book-status-filters" aria-label="Lọc trạng thái học">
          {FILTERS.map(([value, label]) => (
            <button
              type="button"
              key={value}
              className={filter === value ? "is-active" : ""}
              onClick={() => setFilter(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <section
          className="book-deck-section"
          aria-labelledby="book-decks-heading"
        >
          <div className="book-detail-section-heading">
            <h2 id="book-decks-heading">Các bộ thẻ trong sách</h2>
          </div>
          {loading ? (
            <p className="book-state" role="status">
              Đang tải các bộ thẻ…
            </p>
          ) : (
            <div className="book-deck-list">
              {visibleDecks.map((deck, index) => {
                const status = deckLearningStatus(deck);
                return (
                  <button
                    type="button"
                    className="book-deck-item"
                    key={deck.id}
                    onClick={() => openDeck(deck)}
                    aria-label={`Mở ${deck.title}`}
                  >
                    <span className="book-deck-order">{index + 1}</span>
                    <span className="book-deck-copy">
                      <strong>
                        Bài {index + 1} – {deck.title}
                      </strong>
                      <small>
                        {deck.card_count ?? deck.cards?.length ?? 0} thẻ
                      </small>
                    </span>
                    <span className={`book-deck-status is-${status}`}>
                      {statusLabel(status)}
                    </span>
                    <span className="book-deck-icon">
                      {status === "completed" ? (
                        <FaBookOpen aria-hidden="true" />
                      ) : status === "learning" ? (
                        <FaRegBookmark aria-hidden="true" />
                      ) : (
                        <FaGraduationCap aria-hidden="true" />
                      )}
                    </span>
                    <span className="book-deck-chevron">
                      <FaChevronRight aria-hidden="true" />
                    </span>
                  </button>
                );
              })}
              {!visibleDecks.length && (
                <p className="book-state">Không có bộ thẻ ở trạng thái này.</p>
              )}
            </div>
          )}
        </section>
        {next && !loading && (
          <button type="button" className="book-continue-button" onClick={loadMore} disabled={loadingMore}>
            {loadingMore ? "Đang tải thêm…" : "Tải thêm bộ thẻ"}
          </button>
        )}
      </div>
    </main>
  );
}
