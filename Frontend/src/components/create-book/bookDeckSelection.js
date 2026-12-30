export function normalizeDeckPage(payload) {
  if (Array.isArray(payload)) return payload;
  return Array.isArray(payload?.results) ? payload.results : [];
}

export function toggleDeckId(deckIds, deckId) {
  const value = Number(deckId);
  return deckIds.includes(value) ? deckIds.filter((id) => id !== value) : [...deckIds, value];
}

export function selectedDeckOrder(deckIds, decks) {
  const byId = new Map(decks.map((deck) => [Number(deck.id), deck]));
  return deckIds.map((id) => byId.get(Number(id))).filter(Boolean);
}
