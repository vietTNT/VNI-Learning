import React from "react";
import { FaBook, FaImage, FaLayerGroup } from "react-icons/fa";
import { bookLevelLabel } from "./bookLevels";
import { coverOptionByKey } from "./bookCoverOptions";

export default function BookReviewStep({ draft, decks }) {
  const systemCover = draft.cover.type === "system" ? coverOptionByKey(draft.cover.key) : null;
  const selectedDecks = draft.deckIds.map((id) => decks.find((deck) => Number(deck.id) === Number(id))).filter(Boolean);
  return (
    <section className="create-book-step" aria-labelledby="book-review-heading">
      <div className="create-book-step-heading">
        <span className="create-book-step-number">4</span>
        <div>
          <h2 id="book-review-heading">Xác nhận và tạo sách</h2>
          <p>Kiểm tra lại thông tin trước khi lưu sách vào thư viện của bạn.</p>
        </div>
      </div>
      <div className="create-book-review-grid">
        <div className="create-book-review-card"><FaBook aria-hidden="true" /><span>Tên sách</span><strong>{draft.name}</strong></div>
        <div className="create-book-review-card"><FaLayerGroup aria-hidden="true" /><span>Level</span><strong>{bookLevelLabel(draft.level)}</strong></div>
        <div className="create-book-review-card"><FaImage aria-hidden="true" /><span>Ảnh bìa</span><strong>{draft.coverFile?.name || systemCover?.label || "Ảnh hệ thống"}</strong></div>
      </div>
      <div className="create-book-review-decks"><h3>Các bộ flashcard ({selectedDecks.length})</h3><ol>{selectedDecks.map((deck) => <li key={deck.id}>{deck.name || deck.title}</li>)}</ol></div>
    </section>
  );
}
