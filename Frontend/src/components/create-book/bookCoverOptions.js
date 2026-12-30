export const BOOK_COVER_OPTIONS = [
  { key: "sakura_night_n2", label: "Sakura đêm N2", src: "/assets/book_n2_vocabulary_cutout-864.webp" },
  { key: "fuji_sunrise", label: "Phú Sĩ bình minh", src: "/assets/japanese_header_sakura_fuji_overlay.webp" },
  { key: "torii_sunset", label: "Cổng Torii hoàng hôn", src: "/assets/torii-scene.webp" },
  { key: "washi_sakura", label: "Giấy Washi hoa anh đào", src: "/assets/japanese_milk_pink_washi_background.webp" },
];

const BOOK_COVER_ASSETS = new Map(BOOK_COVER_OPTIONS.map((option) => [option.key, option.src]));

export function coverAssetByKey(key) {
  return BOOK_COVER_ASSETS.get(key) || "";
}

export function isKnownSystemCoverKey(key) {
  return BOOK_COVER_ASSETS.has(key);
}

export function mergeBookCoverCatalog(catalog) {
  const rows = Array.isArray(catalog) && catalog.length ? catalog : BOOK_COVER_OPTIONS;
  return rows
    .filter((item) => item && typeof item.key === "string" && typeof item.label === "string")
    .map((item) => ({ key: item.key, label: item.label, src: coverAssetByKey(item.key) }));
}

export function coverOptionByKey(key) {
  return BOOK_COVER_OPTIONS.find((option) => option.key === key) || BOOK_COVER_OPTIONS[0];
}

export function bookCoverPresentation(book) {
  if (book?.cover?.type === "custom" || book?.cover_type === "custom") {
    return {
      src: book?.cover?.url || book?.cover_url || "",
      requiresAuth: true,
    };
  }
  const option = coverOptionByKey(book?.cover?.key || book?.cover_key);
  return { src: option.src, requiresAuth: false };
}
