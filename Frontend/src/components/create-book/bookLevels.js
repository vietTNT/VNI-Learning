export const BOOK_LEVELS = [
  { value: "alphabet", label: "Bảng chữ cái" },
  { value: "n5", label: "N5" },
  { value: "n4", label: "N4" },
  { value: "n3", label: "N3" },
  { value: "n2", label: "N2" },
  { value: "n1", label: "N1" },
];

export function bookLevelLabel(value) {
  return BOOK_LEVELS.find((level) => level.value === value)?.label || value || "Chưa chọn";
}
