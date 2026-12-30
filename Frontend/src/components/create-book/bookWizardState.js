export const BOOK_DRAFT_STORAGE_KEY = "vni:create-book:draft:v1";

export const INITIAL_BOOK_DRAFT = {
  name: "",
  description: "",
  level: "",
  cover: { type: "system", key: "sakura_night_n2" },
  coverFile: null,
  coverPreviewUrl: "",
  deckIds: [],
};

export function updateBookDraft(draft, patch) {
  return { ...draft, ...patch };
}

export function isBookDraftDirty(draft) {
  return Boolean(
    draft.name.trim()
    || draft.description.trim()
    || draft.level
    || draft.deckIds.length
    || draft.cover.type !== "system"
    || draft.cover.key !== INITIAL_BOOK_DRAFT.cover.key,
  );
}

export function serializeBookDraft(draft, currentStep) {
  return JSON.stringify({
    version: 1,
    name: draft.name,
    description: draft.description,
    level: draft.level,
    cover: draft.cover,
    deckIds: draft.deckIds,
    currentStep,
  });
}

export function restoreBookDraft(value) {
  try {
    const parsed = JSON.parse(value);
    if (parsed?.version !== 1) return null;
    return {
      draft: {
        ...INITIAL_BOOK_DRAFT,
        name: typeof parsed.name === "string" ? parsed.name : "",
        description: typeof parsed.description === "string"
          ? parsed.description.slice(0, 200)
          : "",
        level: typeof parsed.level === "string" ? parsed.level : "",
        cover: parsed.cover?.type === "custom"
          ? { type: "custom", key: "" }
          : parsed.cover?.type === "system" && typeof parsed.cover.key === "string"
            ? { type: "system", key: parsed.cover.key }
            : INITIAL_BOOK_DRAFT.cover,
        deckIds: Array.isArray(parsed.deckIds)
          ? parsed.deckIds.map(Number).filter(Number.isInteger)
          : [],
      },
      currentStep: Number.isInteger(parsed.currentStep)
        ? Math.min(4, Math.max(1, parsed.currentStep))
        : 1,
    };
  } catch {
    return null;
  }
}
