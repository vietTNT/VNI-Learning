import React, { useEffect, useMemo, useState } from "react";
import { FaCheck, FaLayerGroup } from "react-icons/fa";
import api from "../../lib/api";
import {
  appendPageResults,
  collectionPageParams,
  getPagePayload,
  nextPageNumber,
} from "../../lib/books";
import { selectedDeckOrder, toggleDeckId } from "./bookDeckSelection";

export default function BookDeckStep({ draft, errors, onChange, onDecksChange }) {
  const [decks, setDecks] = useState([]);
  const [next, setNext] = useState(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let active = true;
    api.get("my-decks/", { params: collectionPageParams({ page: 1 }) })
      .then((response) => {
        if (!active) return;
        const payload = getPagePayload(response);
        setDecks(payload.results);
        setNext(payload.next);
        setPage(1);
      })
      .catch(() => {
        if (active) setLoadError("Không thể tải các bộ flashcard của bạn.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    onDecksChange?.(decks);
  }, [decks, onDecksChange]);

  const loadMore = async () => {
    if (loadingMore) return;
    const nextPage = nextPageNumber(next, page);
    if (!nextPage) return;
    setLoadingMore(true);
    try {
      const response = await api.get("my-decks/", {
        params: collectionPageParams({ page: nextPage }),
      });
      const payload = getPagePayload(response);
      setDecks((current) => appendPageResults(current, payload.results));
      setNext(payload.next);
      setPage(nextPage);
    } catch {
      setLoadError("Không thể tải thêm các bộ flashcard.");
    } finally {
      setLoadingMore(false);
    }
  };

  const selected = useMemo(() => new Set(draft.deckIds), [draft.deckIds]);
  const selectedDecks = useMemo(() => selectedDeckOrder(draft.deckIds, decks), [draft.deckIds, decks]);
  const select = (deckId) => onChange({ deckIds: toggleDeckId(draft.deckIds, deckId) });

  return (
    <section className="create-book-step" aria-labelledby="book-decks-heading">
      <div className="create-book-step-heading">
        <span className="create-book-step-number">3</span>
        <div>
          <h2 id="book-decks-heading">Chọn bộ flashcard</h2>
          <p>Chọn các bộ thẻ của bạn và sắp xếp thứ tự học trong sách.</p>
        </div>
      </div>
      <div className="create-book-deck-summary" aria-live="polite"><FaLayerGroup aria-hidden="true" /> Đã chọn <strong>{draft.deckIds.length}</strong> bộ thẻ</div>
      {loading && <p className="create-book-state" role="status">Đang tải bộ flashcard…</p>}
      {loadError && <p className="create-book-error" role="alert">{loadError}</p>}
      {!loading && !loadError && !decks.length && <p className="create-book-state">Bạn chưa có bộ flashcard nào để thêm vào sách.</p>}
      {!loading && !loadError && Boolean(decks.length) && (
        <div className="create-book-deck-list" role="list" aria-label="Bộ flashcard của tôi">
          {decks.map((deck) => {
            const isSelected = selected.has(Number(deck.id));
            return (
              <button type="button" key={deck.id} className={`create-book-deck-option ${isSelected ? "is-selected" : ""}`} onClick={() => select(deck.id)} aria-pressed={isSelected}>
                <span className="create-book-deck-check">{isSelected && <FaCheck aria-hidden="true" />}</span>
                <span className="create-book-deck-copy"><strong>{deck.name || deck.title}</strong><small>{deck.card_count ?? deck.cards?.length ?? 0} thẻ · {deck.level || "Chưa phân loại"}</small></span>
                {isSelected && <span className="create-book-deck-position">#{draft.deckIds.indexOf(Number(deck.id)) + 1}</span>}
              </button>
            );
          })}
        </div>
      )}
      {next && !loading && (
        <button type="button" className="create-book-load-more" onClick={loadMore} disabled={loadingMore}>
          {loadingMore ? "Đang tải thêm…" : "Tải thêm bộ flashcard"}
        </button>
      )}
      {selectedDecks.length > 0 && <p className="create-book-hint">Thứ tự chọn sẽ là thứ tự các chương trong sách.</p>}
      {errors.deckIds && <p className="create-book-error" role="alert">{errors.deckIds}</p>}
    </section>
  );
}
