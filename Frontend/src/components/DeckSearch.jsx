import React, { useEffect, useRef, useState } from "react";
import { FaSearch, FaTimes } from "react-icons/fa";

export default function DeckSearch({ value, onChange, label }) {
  const [isOpen, setIsOpen] = useState(false);
  const inputRef = useRef(null);

  useEffect(() => {
    if (isOpen) inputRef.current?.focus();
  }, [isOpen]);

  const closeSearch = () => {
    if (value) onChange("");
    setIsOpen(false);
  };

  return (
    <div className={`deck-search ${isOpen || value ? "is-open" : ""}`}>
      <button
        type="button"
        className="deck-search-toggle"
        aria-label={`Mở ${label.toLowerCase()}`}
        aria-expanded={isOpen}
        onClick={() => setIsOpen(true)}
      >
        <FaSearch aria-hidden="true" />
      </button>
      <div className="deck-search-field">
        <FaSearch className="deck-search-icon" aria-hidden="true" />
        <input
          ref={inputRef}
          type="search"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeSearch();
          }}
          placeholder="Tìm bộ flashcard..."
          aria-label={label}
          autoComplete="off"
        />
        {(value || isOpen) && (
          <button
            type="button"
            className="deck-search-close"
            aria-label="Xóa và đóng tìm kiếm"
            onClick={closeSearch}
          >
            <FaTimes aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}
