import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  FaBook,
  FaBookOpen,
  FaChevronRight,
  FaCheck,
  FaSlidersH,
  FaThLarge,
  FaGlobe,
  FaLock,
  FaStar,
  FaUser,
  FaListAlt,
} from "react-icons/fa";
import { useNavigate } from "react-router-dom";
import api from "../lib/api";
import {
  bookDetailPath,
  createN2DungMoriBook,
  isN2StandaloneDeck,
  splitN2VocabularyDecks,
} from "../lib/books";
import BookCover from "./BookCover";
import DeckSearch from "./DeckSearch";
import { bookCoverPresentation } from "./create-book/bookCoverOptions";

const LEVEL_FILTERS = [
  { value: "Tất cả", icon: <FaThLarge aria-hidden="true" /> },
  { value: "Bảng chữ cái", icon: <span aria-hidden="true">あ</span> },
  { value: "N5" },
  { value: "N4" },
  { value: "N3" },
  { value: "N2" },
  { value: "N1" },
];

function bookLevelLabel(level) {
  return (
    {
      alphabet: "Bảng chữ cái",
      n5: "N5",
      n4: "N4",
      n3: "N3",
      n2: "N2",
      n1: "N1",
    }[level] ||
    level ||
    "Chưa phân loại"
  );
}

export default function BookCollectionScreen({
  source,
  books = [],
  decks,
  loading,
  hasMore = false,
  loadingMore = false,
  onLoadMore,
  title,
  description,
  canViewBook = true,
  collectionView = null,
  level: controlledLevel,
  searchQuery: controlledSearchQuery,
  onLevelChange,
  onSearchChange,
  visibilityUpdatingKey = null,
  onToggleBookPublic,
  onToggleLegacyBookPublic,
  onToggleDeckPublic,
}) {
  const [localLevel, setLocalLevel] = useState(source === "library" ? "Tất cả" : "N2");
  const [levelMenuOpen, setLevelMenuOpen] = useState(false);
  const [localSearchQuery, setLocalSearchQuery] = useState("");
  const levelPickerRef = useRef(null);
  const loadMoreSentinelRef = useRef(null);
  const loadMoreInFlightRef = useRef(false);
  const navigate = useNavigate();
  const level = controlledLevel ?? localLevel;
  const searchQuery = controlledSearchQuery ?? localSearchQuery;
  const requestedView =
    source === "library" || source === "community"
      ? collectionView ?? new URLSearchParams(globalThis.location?.search || "").get("view")
      : null;
  const libraryView =
    requestedView === "books" || requestedView === "flashcards"
      ? requestedView
      : "all";
  const changeLevel = (value) => {
    if (controlledLevel === undefined) setLocalLevel(value);
    onLevelChange?.(value);
  };
  const changeSearch = (value) => {
    if (controlledSearchQuery === undefined) setLocalSearchQuery(value);
    onSearchChange?.(value);
  };

  useEffect(() => {
    if (!levelMenuOpen) return undefined;
    const closeOnOutsideClick = (event) => {
      if (!levelPickerRef.current?.contains(event.target)) {
        setLevelMenuOpen(false);
      }
    };
    const closeOnEscape = (event) => {
      if (event.key === "Escape") setLevelMenuOpen(false);
    };
    document.addEventListener("pointerdown", closeOnOutsideClick);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsideClick);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [levelMenuOpen]);

  useEffect(() => {
    if (!loadingMore) loadMoreInFlightRef.current = false;
  }, [loadingMore]);

  useEffect(() => {
    if (
      loading ||
      loadingMore ||
      !hasMore ||
      typeof onLoadMore !== "function" ||
      typeof globalThis.IntersectionObserver !== "function"
    ) {
      return undefined;
    }

    const sentinel = loadMoreSentinelRef.current;
    if (!sentinel) return undefined;

    const observer = new globalThis.IntersectionObserver(
      (entries) => {
        if (
          !entries.some((entry) => entry.isIntersecting) ||
          loadMoreInFlightRef.current
        ) {
          return;
        }

        loadMoreInFlightRef.current = true;
        observer.unobserve(sentinel);
        onLoadMore();
      },
      { rootMargin: "0px 0px 240px" },
    );

    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, loading, loadingMore, onLoadMore]);

  const book = useMemo(() => createN2DungMoriBook(decks), [decks]);
  const visibleBooks = books.filter((item) => {
    if (libraryView === "flashcards") return false;
    const matchesLevel =
      level === "Tất cả" || bookLevelLabel(item.level) === level;
    const text =
      `${item.name || ""} ${item.description || ""}`.toLocaleLowerCase("vi");
    return (
      matchesLevel && text.includes(searchQuery.trim().toLocaleLowerCase("vi"))
    );
  });
  const outsideBookDecks = useMemo(
    () => splitN2VocabularyDecks(decks).outsideBook,
    [decks],
  );
  const bookMatchesSearch = book.title
    .toLocaleLowerCase("vi")
    .includes(searchQuery.trim().toLocaleLowerCase("vi"));
  const showBook =
    libraryView !== "flashcards" &&
    canViewBook &&
    (level === "N2" || level === "Tất cả") &&
    bookMatchesSearch &&
    book.totalDecks > 0;
  const legacyBookIsPublic =
    book.totalDecks > 0 && book.decks.every((deck) => Boolean(deck.is_public));
  const visibleOutsideBookDecks = outsideBookDecks.filter((deck) => {
    if (libraryView === "books") return false;
    const visibleForLevel =
      level === "Tất cả" ||
      bookLevelLabel(deck.level) === level ||
      (level === "N2" && isN2StandaloneDeck(deck));
    return (
      visibleForLevel &&
      String(deck.title || "")
        .toLocaleLowerCase("vi")
        .includes(searchQuery.trim().toLocaleLowerCase("vi"))
    );
  });
  const openBook = () => navigate(bookDetailPath(source));
  const openOutsideBookDeck = async (deck) => {
    if (source === "community") {
      navigate(`/community/decks/${deck.id}`);
      return;
    }
    try {
      const response = await api.get(`decks/${deck.id}/`);
      navigate("/study", {
        state: {
          deck: response.data,
          ...(source === "community" ? { readOnly: true } : {}),
        },
      });
    } catch {
      alert("Không thể tải bộ thẻ.");
    }
  };

  const openCreatedBook = (createdBook) =>
    navigate(`/books/${createdBook.id}?source=${source}`);

  const renderVisibilityToggle = (item, type, subject) => {
    const onToggle =
      type === "book"
        ? onToggleBookPublic
        : type === "legacy-book"
          ? onToggleLegacyBookPublic
          : onToggleDeckPublic;
    if (source !== "library" || typeof onToggle !== "function") return null;

    const isPublic = Boolean(item.is_public);
    const updateKey = `${type}:${item.id}`;
    const isUpdating = visibilityUpdatingKey === updateKey;
    const handleToggle = () =>
      type === "legacy-book" ? onToggle(item) : onToggle(item.id);
    return (
      <button
        type="button"
        className="book-public-toggle"
        onClick={(event) => {
          event.stopPropagation();
          void handleToggle();
        }}
        disabled={isUpdating}
        aria-pressed={isPublic}
        aria-label={
          isUpdating
            ? "Đang cập nhật trạng thái"
            : isPublic
              ? `Chuyển ${subject} sang riêng tư`
              : `Công khai ${subject}`
        }
        title={isPublic ? "Ẩn khỏi cộng đồng" : "Hiển thị trên cộng đồng"}
      >
        {isPublic ? (
          <FaLock aria-hidden="true" />
        ) : (
          <FaGlobe aria-hidden="true" />
        )}
        <span className="book-public-toggle-copy">
          {isUpdating
            ? "Đang cập nhật…"
            : isPublic
              ? "Đang công khai"
              : "Đăng lên cộng đồng"}
        </span>
      </button>
    );
  };

  return (
    <main className="book-collection-page">
      <div className="book-collection-shell">
        <header className="book-collection-header">
          <div className="book-collection-title-wrap">
            <span className="book-heading-icon">
              <FaBook aria-hidden="true" />
            </span>
            <div>
              <h1>{title}</h1>
              {description && <p>{description}</p>}
            </div>
          </div>
        </header>

        <div className="book-level-row">
          <div className="book-level-picker" ref={levelPickerRef}>
            <button
              type="button"
              className="book-level-trigger"
              aria-haspopup="listbox"
              aria-expanded={levelMenuOpen}
              onClick={() => setLevelMenuOpen((open) => !open)}
            >
              <FaSlidersH aria-hidden="true" />
              <span>Chọn level</span>
            </button>
            {levelMenuOpen && (
              <div
                className="book-level-menu"
                role="listbox"
                aria-label="Chọn level"
              >
                {LEVEL_FILTERS.map(({ value, icon }) => (
                  <button
                    type="button"
                    role="option"
                    key={value}
                    aria-selected={level === value}
                    className={`book-level-option ${level === value ? "is-active" : ""}`}
                    onClick={() => {
                      changeLevel(value);
                      setLevelMenuOpen(false);
                    }}
                  >
                    <span className="book-level-option-icon">{icon}</span>
                    <span>{value}</span>
                    {level === value && <FaCheck aria-hidden="true" />}
                  </button>
                ))}
              </div>
            )}
          </div>
          <DeckSearch
            value={searchQuery}
            onChange={changeSearch}
            label={`Tìm kiếm sách trong ${title.toLowerCase()}`}
          />
        </div>

        <section
          className="book-section"
          aria-label={
            source === "community"
              ? "Sách và flashcard công khai"
              : "Sách và flashcard của bạn"
          }
        >
          {loading ? (
            <p className="book-state" role="status">
              Đang tải sách…
            </p>
          ) : visibleBooks.length ||
            showBook ||
            visibleOutsideBookDecks.length ? (
            <>

              {visibleBooks.map((createdBook, index) => {
                const cover = bookCoverPresentation(createdBook);
                return (
                  <article
                    className="book-card"
                    key={`book-${createdBook.id}`}
                    onClick={() => openCreatedBook(createdBook)}
                    role="link"
                    tabIndex={0}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        openCreatedBook(createdBook);
                      }
                    }}
                    aria-label={`Mở ${createdBook.name}`}
                  >
                    <BookCover
                      src={cover.src}
                    requiresAuth={cover.requiresAuth}
                    alt={`Bìa ${createdBook.name}`}
                    priority={index === 0}
                    />
                    <div className="book-card-content">
                      <div className="book-card-badge-row">
                        <span className="book-level-badge">
                          {bookLevelLabel(createdBook.level)}
                        </span>
                        {renderVisibilityToggle(createdBook, "book", "sách")}
                      </div>
                      <h3>{createdBook.name}</h3>
                      <p className="book-meta">
                        <strong>
                          {createdBook.deck_count ??
                            createdBook.ordered_decks?.length ??
                            0}{" "}
                          bộ thẻ
                        </strong>{" "}
                        · {createdBook.total_card_count ?? 0} thẻ
                      </p>
                      {source === "community" && createdBook.author_name && (
                        <p className="book-author">
                          Đăng bởi {createdBook.author_name}
                        </p>
                      )}
                      <p className="book-description">
                        {createdBook.description || "Sách flashcard của bạn."}
                      </p>
                      <div className="book-card-actions">
                        <button
                          type="button"
                          className="book-open-button"
                          onClick={(event) => {
                            event.stopPropagation();
                            openCreatedBook(createdBook);
                          }}
                        >
                          Mở sách <FaChevronRight aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
              {showBook && (
                <article
                  className="book-card"
                  onClick={openBook}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      openBook();
                    }
                  }}
                  role="link"
                  tabIndex={0}
                  aria-label={`Mở ${book.title}`}
                >
                  <BookCover priority={visibleBooks.length === 0} />
                  <div className="book-card-content">
                    <div className="book-card-badge-row">
                      <span className="book-level-badge">{book.level}</span>
                      {renderVisibilityToggle(
                        { ...book, is_public: legacyBookIsPublic },
                        "legacy-book",
                        "sách",
                      )}
                    </div>
                    <h3>{book.title}</h3>
                    <p className="book-meta">
                      <strong>{book.totalDecks} bộ thẻ</strong>
                    </p>
                    <p className="book-description">{book.description}</p>
                    <div
                      className="book-progress"
                      aria-label={`Đã học ${book.progressSummary.completedDecks} trên ${book.totalDecks} bộ`}
                    >
                      <div className="book-progress-label">
                        <span className="book-progress-icon">
                          <FaBookOpen aria-hidden="true" />
                        </span>
                        <span>
                          Đã học{" "}
                          <strong>
                            {book.progressSummary.completedDecks}/
                            {book.totalDecks}
                          </strong>{" "}
                          bộ
                        </span>
                      </div>
                      <div className="book-progress-track">
                        <i
                          style={{
                            width: `${book.progressSummary.percent}%`,
                          }}
                        />
                      </div>
                    </div>
                    <button
                      type="button"
                      className="book-open-button"
                      onClick={(event) => {
                        event.stopPropagation();
                        openBook();
                      }}
                    >
                      Xem bộ thẻ <FaChevronRight aria-hidden="true" />
                    </button>
                  </div>
                </article>
              )}

              {visibleOutsideBookDecks.map((deck) => {
                const deckLabel = isN2StandaloneDeck(deck) ? "N2 · Flashcard" : null;
                const visibilityToggle = renderVisibilityToggle(deck, "deck", "flashcard");
                return (
                  <article
                    className="book-card book-standalone-card"
                    key={deck.id}
                    onClick={() => openOutsideBookDeck(deck)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        openOutsideBookDeck(deck);
                      }
                    }}
                    role="link"
                    tabIndex={0}
                    aria-label={`Mở ${deck.title}`}
                  >
                    <div className="book-card-content">
                      <div className="standalone-deck-heading">
                        <div className="standalone-deck-visual" aria-hidden="true">
                          <span className="standalone-deck-card standalone-deck-card-back" />
                          <span className="standalone-deck-card standalone-deck-card-middle" />
                          <span className="standalone-deck-card standalone-deck-card-front">
                            <FaStar />
                          </span>
                        </div>
                        <div className="standalone-deck-summary">
                          {(deckLabel || visibilityToggle) && (
                            <div className="book-card-badge-row">
                              {deckLabel && (
                                <span className="book-level-badge">{deckLabel}</span>
                              )}
                              {visibilityToggle}
                            </div>
                          )}
                          <h3>{deck.title}</h3>
                          <p className="book-meta">
                            <strong>
                              {deck.card_count ?? deck.cards?.length ?? 0} thẻ
                            </strong>
                          </p>
                        </div>
                      </div>
                      <div className="standalone-deck-details">
                        {source === "community" && deck.author_name && (
                          <p className="book-author standalone-deck-detail">
                            <span className="standalone-deck-detail-icon" aria-hidden="true">
                              <FaUser />
                            </span>
                            <span>Đăng bởi {deck.author_name}</span>
                          </p>
                        )}
                        <p className="book-description standalone-deck-detail">
                          <span className="standalone-deck-detail-icon" aria-hidden="true">
                            <FaListAlt />
                          </span>
                          <span>
                            {isN2StandaloneDeck(deck)
                              ? "Bộ thẻ học độc lập, không thuộc Sách Từ Vựng N2."
                              : "Bộ thẻ độc lập trong cộng đồng học tập."}
                          </span>
                        </p>
                      </div>
                      <div className="book-card-actions">
                        <button
                          type="button"
                          className="book-open-button"
                          onClick={(event) => {
                            event.stopPropagation();
                            openOutsideBookDeck(deck);
                          }}
                        >
                          Xem bộ thẻ <FaChevronRight aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </>
          ) : (
            <p className="book-state">
              {source === "community"
                ? "Chưa có sách hoặc flashcard công khai phù hợp với bộ lọc này."
                : "Chưa có sách phù hợp với bộ lọc này."}
            </p>
          )}
        </section>
        {hasMore && (
          <div
            ref={loadMoreSentinelRef}
            className="book-load-sentinel"
            style={{ minHeight: 1 }}
            aria-hidden="true"
          />
        )}
      </div>
    </main>
  );
}
