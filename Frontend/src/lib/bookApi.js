import api from "./api";

export async function fetchBookCoverCatalog() {
  const response = await api.get("book-covers/");
  return Array.isArray(response.data?.results) ? response.data.results : [];
}

export async function createBook(draft) {
  const cover = { type: draft.cover.type, key: draft.cover.key || "" };
  if (!draft.coverFile) {
    const response = await api.post("books/", {
      name: draft.name.trim(),
      description: draft.description.trim(),
      level: draft.level,
      cover,
      deck_ids: draft.deckIds,
    });
    return response.data;
  }

  const formData = new FormData();
  formData.append("name", draft.name.trim());
  formData.append("description", draft.description.trim());
  formData.append("level", draft.level);
  formData.append("cover", JSON.stringify(cover));
  formData.append("deck_ids", JSON.stringify(draft.deckIds));
  formData.append("cover_file", draft.coverFile);
  const response = await api.post("books/", formData);
  return response.data;
}
