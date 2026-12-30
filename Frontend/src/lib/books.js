const BOOK_ID = "n2-dung-mori";
export const COLLECTION_PAGE_SIZE = 12;
const N2_STANDALONE_DECK_TITLE = "bai 39 chuong 4";

export const N2_DUNG_MORI_BOOK = {
  id: BOOK_ID,
  title: "Sách Từ Vựng N2 ",
  level: "N2",
};

const COMPLETED = new Set([
  "completed",
  "complete",
  "mastered",
  "done",
  "review",
]);
const LEARNING = new Set(["learning", "in_progress", "in-progress", "active"]);

export function deckLearningStatus(deck) {
  const value = String(
    deck.learning_status || deck.study_status || deck.status || "",
  ).toLowerCase();
  if (COMPLETED.has(value)) return "completed";
  if (LEARNING.has(value)) return "learning";
  return "not-started";
}

export function sortDecksByCreationTime(decks = []) {
  return [...decks].sort((left, right) => {
    const leftTime = Date.parse(left.created_at || "");
    const rightTime = Date.parse(right.created_at || "");
    const leftValid = Number.isFinite(leftTime);
    const rightValid = Number.isFinite(rightTime);
    if (leftValid && rightValid && leftTime !== rightTime)
      return leftTime - rightTime;
    if (leftValid !== rightValid) return leftValid ? -1 : 1;
    return Number(left.id || 0) - Number(right.id || 0);
  });
}

function normalizeDeckTitle(title) {
  return String(title || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

// "Bài 39 – chương 4" is a standalone flashcard deck, not a chapter of the
// N2 vocabulary book. The API title has historically used different dash and
// spacing variants, so match the normalized title and any descriptive suffix.
export function isN2StandaloneDeck(deck) {
  const title = normalizeDeckTitle(deck?.title);
  return (
    title === N2_STANDALONE_DECK_TITLE ||
    title.startsWith(`${N2_STANDALONE_DECK_TITLE} `)
  );
}

export function isN2BookDeck(deck) {
  if (Object.prototype.hasOwnProperty.call(deck || {}, "book_id")) {
    return deck.book_id === BOOK_ID;
  }
  // Keep the legacy title-based fallback while older API deployments are
  // still serving decks without book metadata.
  return !isN2StandaloneDeck(deck);
}

export function splitN2VocabularyDecks(decks = []) {
  const normalizedDecks = sortDecksByCreationTime(
    Array.isArray(decks) ? decks : [],
  );
  return normalizedDecks.reduce(
    (groups, deck) => {
      const group = isN2BookDeck(deck) ? "bookDecks" : "outsideBook";
      groups[group].push(deck);
      return groups;
    },
    { bookDecks: [], outsideBook: [] },
  );
}

export function createN2DungMoriBook(decks = []) {
  const { bookDecks } = splitN2VocabularyDecks(decks);
  const completedDecks = bookDecks.filter(
    (deck) => deckLearningStatus(deck) === "completed",
  ).length;
  const learningDecks = bookDecks.filter(
    (deck) => deckLearningStatus(deck) === "learning",
  ).length;

  return {
    ...N2_DUNG_MORI_BOOK,
    decks: bookDecks,
    totalDecks: bookDecks.length,
    totalCards: bookDecks.reduce(
      (total, deck) =>
        total + Number(deck.card_count ?? deck.cards?.length ?? 0),
      0,
    ),
    progressSummary: {
      completedDecks,
      learningDecks,
      percent: bookDecks.length
        ? Math.round((completedDecks / bookDecks.length) * 100)
        : 0,
    },
  };
}

export function bookDetailPath(source) {
  return `/books/${BOOK_ID}?source=${source}`;
}

export function isN2BookCreator(account) {
  return account?.is_n2_book_creator === true;
}

export function getPagePayload(response) {
  const payload = response?.data ?? response;
  if (Array.isArray(payload)) {
    return { results: payload, count: payload.length, next: null };
  }
  const results = Array.isArray(payload?.results) ? payload.results : [];
  return {
    results,
    count: Number.isFinite(Number(payload?.count)) ? Number(payload.count) : results.length,
    next: payload?.next || null,
  };
}

export function appendPageResults(current = [], incoming = []) {
  const byId = new Map(current.map((item) => [String(item.id), item]));
  for (const item of incoming) byId.set(String(item.id), item);
  return [...byId.values()];
}

export function nextPageNumber(next, currentPage) {
  if (!next) return null;
  try {
    const value = Number(new URL(next, "https://vni-learning.local").searchParams.get("page"));
    if (Number.isInteger(value) && value > 0) return value;
  } catch {
    // The backend may return a relative URL without a parsable page value.
  }
  return currentPage + 1;
}

export function levelFilterValue(label) {
  return {
    "Bảng chữ cái": "alphabet",
    N5: "n5",
    N4: "n4",
    N3: "n3",
    N2: "n2",
    N1: "n1",
  }[label] || "";
}

export function collectionPageParams({
  page,
  level = "",
  search = "",
  ordering = "",
}) {
  const params = { page, page_size: COLLECTION_PAGE_SIZE };
  if (level) params.level = level;
  if (search) params.search = search;
  if (ordering) params.ordering = ordering;
  return params;
}

export function statusLabel(status) {
  return (
    {
      completed: "Đã học",
      learning: "Đang học",
      "not-started": "Chưa học",
    }[status] || "Chưa học"
  );
}
