import React from "react";
import { FaCheck } from "react-icons/fa";
import { BOOK_LEVELS } from "./bookLevels";

export default function BasicInfoStep({ draft, errors, onChange, onBlur }) {
  return (
    <section className="create-book-step" aria-labelledby="book-basic-heading">
      <div className="create-book-step-heading">
        <span className="create-book-step-number" aria-hidden="true">1</span>
        <div>
          <p className="create-book-step-kicker">Bước 1/4</p>
          <h2 id="book-basic-heading">Thông tin cơ bản</h2>
          <p>Đặt tên và chọn level để sách xuất hiện đúng trong thư viện.</p>
        </div>
      </div>

      <div className="create-book-form-grid">
        <label className="create-book-field create-book-field-wide">
          <span>Tên sách <b aria-hidden="true">*</b></span>
          <input
            value={draft.name}
            maxLength={150}
            onBlur={() => onBlur("name")}
            onChange={(event) => onChange({ name: event.target.value })}
            aria-invalid={Boolean(errors.name)}
            aria-describedby={errors.name ? "book-name-error" : undefined}
            placeholder="Ví dụ: Sổ tay từ vựng N3"
            autoFocus
          />
          {errors.name && <small id="book-name-error" className="create-book-error">{errors.name}</small>}
        </label>

        <fieldset className="create-book-field create-book-field-wide create-book-level-field">
          <legend>Level <b aria-hidden="true">*</b></legend>
          <div
            className="create-book-level-list"
            role="radiogroup"
            aria-label="Level sách"
            aria-invalid={Boolean(errors.level)}
            aria-describedby={errors.level ? "book-level-error" : undefined}
          >
            {BOOK_LEVELS.map(({ value, label }) => {
              const selected = draft.level === value;
              return (
                <button
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  className={`create-book-level-chip ${selected ? "is-selected" : ""}`}
                  key={value}
                  onBlur={() => onBlur("level")}
                  onClick={() => onChange({ level: value })}
                >
                  <span>{label}</span>
                  {selected && <FaCheck aria-hidden="true" />}
                </button>
              );
            })}
          </div>
          {errors.level && <small id="book-level-error" className="create-book-error">{errors.level}</small>}
        </fieldset>

        <label className="create-book-field create-book-field-wide">
          <span>Mô tả <em>(không bắt buộc)</em></span>
          <textarea
            value={draft.description}
            maxLength={200}
            rows={4}
            onChange={(event) => onChange({ description: event.target.value.slice(0, 200) })}
            aria-describedby="book-description-hint"
            placeholder="Mô tả ngắn giúp bạn nhận ra nội dung sách."
          />
          <small id="book-description-hint" className="create-book-hint">
            {draft.description.length}/200 ký tự
          </small>
        </label>
      </div>
    </section>
  );
}
