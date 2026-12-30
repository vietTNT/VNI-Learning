import React, { useEffect, useMemo, useRef, useState } from "react";
import api from "../lib/api";

const SAMPLES = {
  japanese: [
    ["食べる", "たべる", "ăn"],
    ["勉強", "べんきょう", "học tập"],
    ["凹む", "へこむ", "lõm, buồn, suy sụp"],
  ],
  english: [
    ["apple", "quả táo"],
    ["study", "học tập"],
    ["depressed", "buồn, suy sụp"],
  ],
};

const decodeSeparator = (kind, custom, column) => {
  if (column && kind === "tab") return "\t";
  if (column && kind === "comma") return ",";
  if (!column && kind === "newline") return "\n";
  if (!column && kind === "semicolon") return ";";
  return custom.replaceAll("\\t", "\t").replaceAll("\\n", "\n");
};

const quoteField = (value, columnSeparator, cardSeparator) => {
  if (
    ![columnSeparator, cardSeparator, '"', "\n"].some(
      (part) => part && value.includes(part),
    )
  )
    return value;
  return `"${value.replaceAll('"', '""')}"`;
};

const normalize = (value, english = false) => {
  const normalized = String(value || "")
    .normalize("NFKC")
    .trim()
    .replace(/\s+/g, " ");
  return english ? normalized.toLocaleLowerCase("en") : normalized;
};

const validatePreviewCard = (card, schema) => {
  const front = String(card.front_content || "").trim();
  const reading = String(card.front_reading || "").trim();
  const back = String(card.back_content || "").trim();
  const errors = [];
  const warnings = [];
  if (!front)
    errors.push(
      schema === "japanese" ? "Thiếu Kanji/Từ vựng." : "Thiếu từ vựng.",
    );
  if (schema === "japanese" && !reading) errors.push("Thiếu Hiragana.");
  if (!back) errors.push("Thiếu nghĩa.");
  if (front.length > 255) errors.push("Từ vựng vượt quá 255 ký tự.");
  if (reading.length > 255) errors.push("Hiragana vượt quá 255 ký tự.");
  if (back.length > 2000) errors.push("Nghĩa vượt quá 2000 ký tự.");
  if (reading && !/^[\u3040-\u309f\u30fc・\s]+$/.test(reading))
    warnings.push(
      "Cách đọc có Kanji, Latin hoặc ký tự bất thường; hãy kiểm tra lại.",
    );
  return { errors, warnings };
};

export default function BulkImportModal({
  open,
  onClose,
  onImport,
  existingCards,
  frontLang,
}) {
  const initialSchema = String(frontLang).toLowerCase().startsWith("japan")
    ? "japanese"
    : "english";
  const [schema, setSchema] = useState(initialSchema);
  const [rawText, setRawText] = useState("");
  const [columnType, setColumnType] = useState("tab");
  const [customColumn, setCustomColumn] = useState("|");
  const [cardType, setCardType] = useState("newline");
  const [customCard, setCustomCard] = useState("###");
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [duplicatePolicy, setDuplicatePolicy] = useState("skip");
  const closeRef = useRef(null);
  const requestId = useRef(0);

  // Re-open with the form's current language as the safe default.  This keeps
  // the modal aligned with an existing manual deck without changing a user's
  // explicit schema choice while it is open.
  useEffect(() => {
    if (!open) return;
    setSchema(
      String(frontLang).toLowerCase().startsWith("japan")
        ? "japanese"
        : "english",
    );
  }, [open, frontLang]);

  const columnSeparator = decodeSeparator(columnType, customColumn, true);
  const cardSeparator = decodeSeparator(cardType, customCard, false);
  const sampleText = useMemo(
    () =>
      SAMPLES[schema]
        .map((row) =>
          row
            .map((value) => quoteField(value, columnSeparator, cardSeparator))
            .join(columnSeparator),
        )
        .join(cardSeparator),
    [schema, columnSeparator, cardSeparator],
  );
  const visibleSample = sampleText
    .replaceAll("\t", "[Tab]")
    .replaceAll("\n", "\n");
  const schemaLabel =
    schema === "japanese"
      ? "Kanji [Tab] Hiragana [Tab] Nghĩa"
      : "Từ vựng [Tab] Nghĩa";

  const analyze = async () => {
    if (!rawText.trim()) {
      setPreview(null);
      setError("");
      return;
    }
    const id = ++requestId.current;
    setLoading(true);
    setError("");
    try {
      const response = await api.post("decks/bulk-import/preview/", {
        language_schema: schema,
        raw_text: rawText,
        column_separator: columnType,
        custom_column_separator: columnType === "custom" ? customColumn : null,
        card_separator: cardType,
        custom_card_separator: cardType === "custom" ? customCard : null,
      });
      if (id !== requestId.current) return;
      const existing = new Set(
        existingCards
          .filter((card) => card.front?.trim())
          .map((card) =>
            schema === "japanese"
              ? `${normalize(card.front)}\u0000${normalize(card.reading)}`
              : normalize(card.front, true),
          ),
      );
      const cards = response.data.cards.map((card) => {
        const key =
          schema === "japanese"
            ? `${normalize(card.front_content)}\u0000${normalize(card.front_reading)}`
            : normalize(card.front_content, true);
        if (!existing.has(key) || card.status === "invalid") return card;
        return {
          ...card,
          status: "duplicate",
          warnings: [...card.warnings, "Trùng với thẻ đang có trong form."],
        };
      });
      const summary = { ...response.data.summary };
      const formDuplicates = cards.filter(
        (card, index) =>
          card.status === "duplicate" &&
          response.data.cards[index].status !== "duplicate",
      ).length;
      summary.duplicate += formDuplicates;
      summary.valid = Math.max(0, summary.valid - formDuplicates);
      summary.warning = Math.max(0, summary.warning - formDuplicates);
      setPreview({ ...response.data, cards, summary });
    } catch (requestError) {
      if (id === requestId.current) {
        setPreview(null);
        setError(
          requestError?.response?.data?.error || "Không thể phân tích dữ liệu.",
        );
      }
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!open || !rawText.trim()) return undefined;
    const timer = window.setTimeout(analyze, 400);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, rawText, schema, columnType, customColumn, cardType, customCard]);

  useEffect(() => {
    if (open) closeRef.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const escape = (event) => {
      if (event.key === "Escape" && !loading) onClose();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [open, loading, onClose]);

  if (!open) return null;
  const importable =
    preview?.cards.filter((card) => {
      const fieldsPresent =
        card.front_content?.trim() &&
        card.back_content?.trim() &&
        (schema !== "japanese" || card.front_reading?.trim());
      return (
        fieldsPresent &&
        (card.status === "valid" ||
          card.status === "warning" ||
          (duplicatePolicy === "keep" && card.status === "duplicate"))
      );
    }) || [];
  const updateCard = (index, field, value) =>
    setPreview((current) => {
      const existing = new Set(
        existingCards
          .filter((card) => card.front?.trim())
          .map((card) =>
            schema === "japanese"
              ? `${normalize(card.front)}\u0000${normalize(card.reading)}`
              : normalize(card.front, true),
          ),
      );
      const seen = new Set();
      const cards = current.cards.map((card, cardIndex) => {
        const next = cardIndex === index ? { ...card, [field]: value } : card;
        const { errors, warnings } = validatePreviewCard(next, schema);
        const retainedWarnings = (next.warnings || []).filter(
          (message) =>
            !message.startsWith("Trùng với thẻ") &&
            !message.startsWith("Cách đọc có Kanji"),
        );
        const key =
          schema === "japanese"
            ? `${normalize(next.front_content)}\u0000${normalize(next.front_reading)}`
            : normalize(next.front_content, true);
        const isDuplicate = Boolean(
          next.front_content?.trim() && (existing.has(key) || seen.has(key)),
        );
        if (next.front_content?.trim()) seen.add(key);
        if (existing.has(key))
          warnings.push("Trùng với thẻ đang có trong form.");
        else if (isDuplicate)
          warnings.push("Trùng với thẻ khác trong dữ liệu vừa nhập.");
        return {
          ...next,
          errors,
          warnings: [...retainedWarnings, ...warnings],
          status: errors.length
            ? "invalid"
            : isDuplicate
              ? "duplicate"
              : retainedWarnings.length || warnings.length
                ? "warning"
                : "valid",
        };
      });
      const summary = {
        total: cards.length,
        valid: cards.filter((card) => card.status === "valid").length,
        warning: cards.filter((card) => card.status === "warning").length,
        invalid: cards.filter((card) => card.status === "invalid").length,
        duplicate: cards.filter((card) => card.status === "duplicate").length,
      };
      return {
        ...current,
        cards,
        summary: { ...summary, importable: summary.valid + summary.warning },
      };
    });
  const insertSample = () => {
    if (
      !rawText ||
      window.confirm(
        "Dữ liệu hiện tại sẽ được thay bằng dữ liệu mẫu. Tiếp tục?",
      )
    )
      setRawText(sampleText);
  };
  const clearImportData = () => {
    requestId.current += 1;
    setRawText("");
    setPreview(null);
    setError("");
    setLoading(false);
  };

  return (
    <div className="bulk-import-overlay fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/60 sm:p-4">
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="bulk-title"
        className="bulk-import-dialog flex h-full w-full flex-col overflow-hidden bg-white sm:max-h-[94vh] sm:max-w-6xl sm:rounded-2xl sm:shadow-2xl"
      >
        <header className="bulk-import-header flex items-start justify-between border-b px-4 py-4 sm:px-6">
          <div>
            <h2 id="bulk-title" className="text-xl font-extrabold">
              Nhập dữ liệu hàng loạt
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Đóng nhập hàng loạt"
            className="min-h-11 min-w-11 rounded-lg border text-xl"
          >
            ×
          </button>
        </header>
        <div className="bulk-import-content min-h-0 flex-1 space-y-5 overflow-y-auto p-4 sm:p-6">
          <fieldset>
            <legend className="mb-2 font-bold">Loại dữ liệu</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {[
                ["japanese", "Tiếng Nhật — 3 cột"],
                ["english", "Tiếng Anh — 2 cột"],
              ].map(([value, label]) => (
                <label
                  key={value}
                  className={`flex min-h-11 items-center gap-2 rounded-lg border px-3 ${schema === value ? "border-blue-500 bg-blue-50" : ""}`}
                >
                  <input
                    type="radio"
                    name="bulk-schema"
                    checked={schema === value}
                    onChange={() => {
                      setSchema(value);
                      setPreview(null);
                    }}
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="grid gap-4 lg:grid-cols-2">
            <SeparatorGroup
              title="Phân cách giữa các cột"
              name="column-separator"
              value={columnType}
              onChange={setColumnType}
              options={[
                ["tab", "Tab"],
                ["comma", "Dấu phẩy"],
                ["custom", "Tùy chỉnh"],
              ]}
              custom={customColumn}
              setCustom={setCustomColumn}
            />
            <SeparatorGroup
              title="Phân cách giữa các thẻ"
              name="card-separator"
              value={cardType}
              onChange={setCardType}
              options={[
                ["newline", "Dòng mới"],
                ["semicolon", "Dấu chấm phẩy"],
                ["custom", "Tùy chỉnh"],
              ]}
              custom={customCard}
              setCustom={setCustomCard}
            />
          </div>
          {columnSeparator === cardSeparator && (
            <p role="alert" className="rounded-lg bg-red-50 p-3 text-red-700">
              Dấu phân cách cột và thẻ không được giống nhau.
            </p>
          )}
          <section className="bulk-import-sample rounded-xl bg-slate-50 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-bold">Ví dụ định dạng</h3>
              <button
                type="button"
                onClick={insertSample}
                className="min-h-11 rounded-lg border bg-white px-3 font-semibold text-blue-700"
              >
                Chèn dữ liệu mẫu
              </button>
            </div>
            <p className="mt-2 text-sm text-slate-600">
              Mẫu:{" "}
              {schemaLabel.replaceAll(
                "[Tab]",
                columnType === "tab" ? "[Tab]" : columnSeparator,
              )}
            </p>
            <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-white p-3 text-sm">
              {visibleSample}
            </pre>
          </section>
          <label className="block">
            <span className="mb-2 flex items-center justify-between gap-3 font-bold">
              Dữ liệu cần nhập
              <button
                type="button"
                onClick={clearImportData}
                disabled={!rawText && !preview}
                className="bulk-clear-data hidden min-h-9 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-600 disabled:opacity-40 sm:hidden"
              >
                Xóa tất cả
              </button>
            </span>
            <textarea
              aria-label="Dữ liệu cần nhập"
              value={rawText}
              onChange={(event) => setRawText(event.target.value)}
              placeholder={sampleText}
              rows={8}
              maxLength={100000}
              className="bulk-import-textarea min-h-52 w-full rounded-xl border p-3 font-mono text-sm focus:ring-2 focus:ring-blue-500"
            />
          </label>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={analyze}
              disabled={
                loading || !rawText.trim() || columnSeparator === cardSeparator
              }
              className="min-h-11 rounded-lg bg-slate-900 px-4 font-bold text-white disabled:opacity-40"
            >
              {loading ? "Đang phân tích..." : "Phân tích lại"}
            </button>
            {error && (
              <p role="alert" className="text-red-700">
                {error}
              </p>
            )}
          </div>
          {preview && (
            <Preview
              preview={preview}
              schema={schema}
              updateCard={updateCard}
              duplicatePolicy={duplicatePolicy}
              setDuplicatePolicy={setDuplicatePolicy}
            />
          )}
        </div>
        <footer className="bulk-import-footer flex flex-wrap justify-end gap-3 border-t bg-white p-4 sm:px-6">
          <button
            type="button"
            onClick={onClose}
            className="min-h-11 rounded-lg border px-5"
          >
            Hủy
          </button>
          <button
            type="button"
            disabled={!importable.length || loading}
            onClick={() => onImport(importable, schema)}
            className="min-h-11 rounded-lg bg-blue-600 px-5 font-bold text-white disabled:opacity-40"
          >
            Thêm {importable.length} thẻ
          </button>
        </footer>
      </section>
    </div>
  );
}

function SeparatorGroup({
  title,
  name,
  value,
  onChange,
  options,
  custom,
  setCustom,
}) {
  return (
    <fieldset className="bulk-separator-group rounded-xl border p-4">
      <legend className="px-1 font-bold">{title}</legend>
      <div className="mt-2 flex flex-wrap gap-3">
        {options.map(([key, label]) => (
          <label key={key} className="flex min-h-11 items-center gap-2">
            <input
              type="radio"
              name={name}
              checked={value === key}
              onChange={() => onChange(key)}
            />
            {label}
          </label>
        ))}
      </div>
      {value === "custom" && (
        <label className="mt-2 block text-sm">
          <span className="font-semibold">Ký tự phân cách (1–5 ký tự)</span>
          <input
            aria-label={`Ký tự ${title.toLowerCase()}`}
            value={custom}
            maxLength={5}
            onChange={(event) => setCustom(event.target.value)}
            className="mt-1 min-h-11 w-full rounded-lg border px-3"
          />
        </label>
      )}
    </fieldset>
  );
}

function Preview({
  preview,
  schema,
  updateCard,
  duplicatePolicy,
  setDuplicatePolicy,
}) {
  const shown = preview.cards.slice(0, preview.preview_limit || 100);
  return (
    <section aria-label="Xem trước dữ liệu" className="bulk-preview space-y-3">
      <h3 className="text-lg font-extrabold">
        Xem trước {preview.summary.total} thẻ
      </h3>
      {preview.messages.map((message) => (
        <p key={message} className="rounded-lg bg-blue-50 p-3 text-blue-800">
          {message}
        </p>
      ))}
      <div className="bulk-preview-summary grid grid-cols-2 gap-2 sm:grid-cols-5">
        {[
          ["Tổng", "total"],
          ["Hợp lệ", "valid"],
          ["Cảnh báo", "warning"],
          ["Lỗi", "invalid"],
          ["Trùng", "duplicate"],
        ].map(([label, key]) => (
          <div key={key} className="rounded-lg bg-slate-100 p-3">
            <span className="text-sm text-slate-600">{label}</span>
            <strong className="block text-xl">{preview.summary[key]}</strong>
          </div>
        ))}
      </div>
      {preview.summary.duplicate > 0 && (
        <fieldset className="bulk-duplicate-policy rounded-lg border border-amber-300 bg-amber-50 p-3">
          <legend className="font-bold">Xử lý thẻ trùng</legend>
          <div className="flex flex-wrap gap-4">
            {[
              ["skip", "Bỏ qua dòng trùng"],
              ["keep", "Giữ lại"],
              ["edit", "Quay lại chỉnh sửa"],
            ].map(([value, label]) => (
              <label key={value} className="flex min-h-11 items-center gap-2">
                <input
                  type="radio"
                  name="duplicate-policy"
                  checked={duplicatePolicy === value}
                  onChange={() => setDuplicatePolicy(value)}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <div className="bulk-preview-records space-y-3 md:hidden">
        {shown.map((card, index) => (
          <PreviewCard
            key={card.record_number}
            card={card}
            index={index}
            schema={schema}
            updateCard={updateCard}
          />
        ))}
      </div>
      <div className="hidden overflow-x-auto rounded-xl border md:block">
        <table className="w-full min-w-[850px] text-left text-sm">
          <thead className="bg-slate-50">
            <tr>
              <th className="p-3">STT</th>
              <th className="p-3">
                {schema === "japanese" ? "Kanji/Từ vựng" : "Từ vựng"}
              </th>
              {schema === "japanese" && <th className="p-3">Hiragana</th>}
              <th className="p-3">Nghĩa</th>
              <th className="p-3">Trạng thái</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {shown.map((card, index) => (
              <tr key={card.record_number}>
                <td className="p-3">{card.record_number}</td>
                <Editable
                  value={card.front_content}
                  onChange={(value) =>
                    updateCard(index, "front_content", value)
                  }
                />
                {schema === "japanese" && (
                  <Editable
                    value={card.front_reading}
                    onChange={(value) =>
                      updateCard(index, "front_reading", value)
                    }
                  />
                )}
                <Editable
                  value={card.back_content}
                  onChange={(value) => updateCard(index, "back_content", value)}
                />
                <td className="p-3">
                  <Status card={card} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {preview.preview_truncated && (
        <p className="text-sm text-slate-600">
          Chỉ hiển thị {preview.preview_limit} thẻ đầu tiên; tổng số vẫn được
          giữ nguyên.
        </p>
      )}
    </section>
  );
}

const Editable = ({ value, onChange }) => (
  <td className="p-2">
    <input
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className="min-h-10 w-full rounded border px-2"
    />
  </td>
);
const Status = ({ card }) => (
  <div>
    <strong
      className={
        card.status === "invalid"
          ? "text-red-700"
          : card.status === "duplicate"
            ? "text-amber-700"
            : "text-emerald-700"
      }
    >
      {card.status === "valid"
        ? "Hợp lệ"
        : card.status === "warning"
          ? "Cảnh báo"
          : card.status === "duplicate"
            ? "Trùng"
            : "Lỗi"}
    </strong>
    {[...card.errors, ...card.warnings].map((message) => (
      <p key={message} className="mt-1 text-xs text-slate-600">
        {message}
      </p>
    ))}
  </div>
);
const PreviewCard = ({ card, index, schema, updateCard }) => (
  <article className="bulk-preview-record rounded-xl border p-3">
    <div className="mb-3 flex items-center justify-between gap-3">
      <p className="text-sm font-bold">Record {card.record_number}</p>
      <div className="bulk-record-status"><Status card={card} /></div>
    </div>
    <label className="block text-sm">
      Từ vựng
      <input
        value={card.front_content}
        onChange={(event) =>
          updateCard(index, "front_content", event.target.value)
        }
        className="mt-1 min-h-11 w-full rounded border px-2"
      />
    </label>
    {schema === "japanese" && (
      <label className="mt-2 block text-sm">
        Hiragana
        <input
          value={card.front_reading}
          onChange={(event) =>
            updateCard(index, "front_reading", event.target.value)
          }
          className="mt-1 min-h-11 w-full rounded border px-2"
        />
      </label>
    )}
    <label className="mt-2 block text-sm">
      Nghĩa
      <input
        value={card.back_content}
        onChange={(event) =>
          updateCard(index, "back_content", event.target.value)
        }
        className="mt-1 min-h-11 w-full rounded border px-2"
      />
    </label>
  </article>
);
