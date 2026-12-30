import React, { useEffect, useMemo, useRef, useState } from "react";
import { FaCheck, FaCloudUploadAlt, FaImage, FaTrashAlt } from "react-icons/fa";
import { fetchBookCoverCatalog } from "../../lib/bookApi";
import { bookLevelLabel } from "./bookLevels";
import { mergeBookCoverCatalog } from "./bookCoverOptions";
import {
  ACCEPTED_COVER_TYPES,
  detectCoverMime,
  MAX_COVER_BYTES,
  readFileHeader,
} from "./bookCoverValidation";

function CoverArtwork({ src, alt, lazy = false }) {
  const [failedSrc, setFailedSrc] = useState("");
  const [loadedSrc, setLoadedSrc] = useState("");
  const status = !src || failedSrc === src ? "error" : loadedSrc === src ? "ready" : "loading";

  if (status === "error") {
    return (
      <div className="create-book-cover-fallback" role="img" aria-label={alt}>
        <span aria-hidden="true">🌸</span>
        <small>Ảnh bìa Nhật Bản</small>
      </div>
    );
  }

  return (
    <span className="create-book-cover-artwork">
      {status === "loading" && <span className="create-book-cover-image-skeleton" aria-hidden="true" />}
      <img
        src={src}
        alt={alt}
        loading={lazy ? "lazy" : "eager"}
        onLoad={() => setLoadedSrc(src)}
        onError={() => setFailedSrc(src)}
      />
    </span>
  );
}

export default function BookCoverStep({ draft, errors = {}, onChange }) {
  const [activeTab, setActiveTab] = useState(draft.cover.type === "custom" ? "custom" : "system");
  const [catalog, setCatalog] = useState(() => mergeBookCoverCatalog([]));
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState("");
  const [fileError, setFileError] = useState("");
  const mountedRef = useRef(true);
  const validationRunRef = useRef(0);
  const systemTabRef = useRef(null);
  const customTabRef = useRef(null);

  useEffect(() => {
    mountedRef.current = true;
    let active = true;
    fetchBookCoverCatalog()
      .then((items) => {
        if (active) setCatalog(mergeBookCoverCatalog(items));
      })
      .catch(() => {
        if (active) setCatalogError("Không thể làm mới thư viện ảnh. Đang dùng catalog có sẵn.");
      })
      .finally(() => {
        if (active) setCatalogLoading(false);
      });
    return () => {
      active = false;
      mountedRef.current = false;
      validationRunRef.current += 1;
    };
  }, []);

  const selectedSystemCover = useMemo(
    () => (draft.cover.type === "system" ? catalog.find((item) => item.key === draft.cover.key) : null),
    [catalog, draft.cover],
  );
  const customReady = draft.cover.type === "custom" && Boolean(draft.coverFile && draft.coverPreviewUrl);
  const visibleError = fileError || errors.cover || "";

  const activateTab = (tab, focus = false) => {
    setActiveTab(tab);
    if (focus) {
      const target = tab === "system" ? systemTabRef.current : customTabRef.current;
      target?.focus();
    }
  };

  const handleTabKeyDown = (event) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    activateTab(activeTab === "system" ? "custom" : "system", true);
  };

  const chooseSystem = (key) => {
    setFileError("");
    onChange({ cover: { type: "system", key }, coverFile: null });
  };

  const chooseCustom = async (event) => {
    const input = event.currentTarget;
    const file = input.files?.[0] || null;
    if (!file) return;
    const runId = ++validationRunRef.current;
    const declaredType = String(file.type || "").toLowerCase();

    if (!ACCEPTED_COVER_TYPES.includes(declaredType)) {
      setFileError("Ảnh bìa chỉ hỗ trợ JPEG, PNG hoặc WebP.");
      input.value = "";
      return;
    }
    if (file.size > MAX_COVER_BYTES) {
      setFileError("Ảnh bìa không được vượt quá 5 MB.");
      input.value = "";
      return;
    }

    try {
      const detectedType = detectCoverMime(await readFileHeader(file));
      if (!mountedRef.current || runId !== validationRunRef.current) return;
      if (!detectedType || detectedType !== declaredType) {
        setFileError("MIME của ảnh bìa không khớp với nội dung tệp.");
        input.value = "";
        return;
      }
      setFileError("");
      onChange({ cover: { type: "custom", key: "" }, coverFile: file });
      input.value = "";
    } catch {
      if (!mountedRef.current || runId !== validationRunRef.current) return;
      setFileError("Không thể đọc tệp ảnh bìa. Vui lòng chọn ảnh khác.");
      input.value = "";
    }
  };

  const removeCustom = () => {
    validationRunRef.current += 1;
    setFileError("");
    onChange({ cover: { type: "custom", key: "" }, coverFile: null });
  };

  const previewSrc = customReady ? draft.coverPreviewUrl : selectedSystemCover?.src || "";
  const previewLabel = customReady ? "Ảnh bìa tùy chỉnh" : selectedSystemCover?.label || "Ảnh bìa sách";

  return (
    <section className="create-book-step" aria-labelledby="book-cover-heading">
      <div className="create-book-step-heading">
        <span className="create-book-step-number" aria-hidden="true">2</span>
        <div>
          <p className="create-book-step-kicker">Bước 2/4</p>
          <h2 id="book-cover-heading">Chọn ảnh bìa</h2>
          <p>Chọn một ảnh phù hợp với nội dung sách.</p>
        </div>
      </div>

      <div className="create-book-cover-layout">
        <article className="create-book-cover-preview" aria-label="Xem trước sách">
          <CoverArtwork src={previewSrc} alt={`Xem trước ${previewLabel}`} />
          <div className="create-book-cover-preview-copy">
            <strong title={draft.name}>{draft.name || "Sách chưa đặt tên"}</strong>
            <span>{bookLevelLabel(draft.level)}</span>
          </div>
        </article>

        <div className="create-book-cover-choices">
          <div className="create-book-cover-tabs" role="tablist" aria-label="Nguồn ảnh bìa">
            <button
              ref={systemTabRef}
              type="button"
              role="tab"
              id="book-system-tab"
              aria-controls="book-system-panel"
              aria-selected={activeTab === "system"}
              tabIndex={activeTab === "system" ? 0 : -1}
              onClick={() => activateTab("system")}
              onKeyDown={handleTabKeyDown}
            >
              Ảnh có sẵn
            </button>
            <button
              ref={customTabRef}
              type="button"
              role="tab"
              id="book-custom-tab"
              aria-controls="book-custom-panel"
              aria-selected={activeTab === "custom"}
              tabIndex={activeTab === "custom" ? 0 : -1}
              onClick={() => activateTab("custom")}
              onKeyDown={handleTabKeyDown}
            >
              Tải ảnh của bạn
            </button>
          </div>

          {activeTab === "system" ? (
            <div id="book-system-panel" role="tabpanel" aria-labelledby="book-system-tab">
              {catalogError && <p className="create-book-cover-notice" role="status">{catalogError}</p>}
              {catalogLoading ? (
                <div className="create-book-cover-grid" aria-label="Đang tải ảnh bìa" aria-busy="true">
                  {[0, 1, 2, 3].map((item) => <span className="create-book-cover-card-skeleton" key={item} aria-hidden="true" />)}
                </div>
              ) : (
                <div className="create-book-cover-grid" role="radiogroup" aria-label="Ảnh bìa hệ thống">
                  {catalog.map((option) => {
                    const selected = draft.cover.type === "system" && draft.cover.key === option.key;
                    return (
                      <button
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        aria-label={`${option.label}${selected ? ", đã chọn" : ""}`}
                        key={option.key}
                        className={`create-book-cover-option ${selected ? "is-selected" : ""}`}
                        onClick={() => chooseSystem(option.key)}
                      >
                        <CoverArtwork src={option.src} alt={`Ảnh bìa ${option.label}`} lazy />
                        <span className="create-book-cover-option-label">{option.label}</span>
                        {selected && <span className="create-book-cover-selected"><FaCheck aria-hidden="true" /> Đã chọn</span>}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          ) : (
            <div id="book-custom-panel" role="tabpanel" aria-labelledby="book-custom-tab">
              {draft.cover.type === "custom" && !draft.coverFile && (
                <p className="create-book-cover-reselect" role="status">
                  Ảnh tùy chỉnh không được lưu trong bản nháp. Vui lòng chọn lại ảnh để tiếp tục.
                </p>
              )}
              <label className={`create-book-upload ${customReady ? "is-selected" : ""}`}>
                <FaCloudUploadAlt aria-hidden="true" />
                <span>{customReady ? "Thay ảnh bìa" : "Chạm để chọn ảnh"}</span>
                <small>JPG, PNG hoặc WebP · tối đa 5 MB</small>
                <input
                  type="file"
                  accept={ACCEPTED_COVER_TYPES.join(",")}
                  aria-label="Chọn ảnh bìa từ thiết bị"
                  aria-invalid={Boolean(visibleError)}
                  aria-describedby={visibleError ? "book-cover-file-error" : "book-cover-file-hint"}
                  onChange={chooseCustom}
                />
              </label>
              <p id="book-cover-file-hint" className="create-book-upload-hint">
                Ảnh chỉ được giữ trong bộ nhớ cho đến khi bạn xác nhận tạo sách.
              </p>
              {customReady && (
                <div className="create-book-upload-file">
                  <FaImage aria-hidden="true" />
                  <span title={draft.coverFile.name}>{draft.coverFile.name}</span>
                  <button type="button" onClick={removeCustom}>
                    <FaTrashAlt aria-hidden="true" /> Xóa ảnh
                  </button>
                </div>
              )}
              {visibleError && <p id="book-cover-file-error" className="create-book-error" role="alert">{visibleError}</p>}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
