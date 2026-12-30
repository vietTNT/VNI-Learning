import React, { useEffect, useMemo, useRef, useState } from "react";
import { FaArrowLeft, FaArrowRight } from "react-icons/fa";
import { useNavigate } from "react-router-dom";
import BasicInfoStep from "./BasicInfoStep";
import BookCoverStep from "./BookCoverStep";
import BookDeckStep from "./BookDeckStep";
import BookReviewStep from "./BookReviewStep";
import { createBook } from "../../lib/bookApi";
import api from "../../lib/api";
import { appendPageResults } from "../../lib/books";
import {
  BOOK_DRAFT_STORAGE_KEY,
  INITIAL_BOOK_DRAFT,
  isBookDraftDirty,
  restoreBookDraft,
  serializeBookDraft,
  updateBookDraft,
} from "./bookWizardState";
import { bookLevelLabel } from "./bookLevels";
import { isKnownSystemCoverKey } from "./bookCoverOptions";
import "./CreateBookWizard.css";

const STEP_LABELS = ["Thông tin cơ bản", "Chọn ảnh bìa", "Chọn bộ flashcard", "Xác nhận"];

function readStoredWizard() {
  try {
    return restoreBookDraft(sessionStorage.getItem(BOOK_DRAFT_STORAGE_KEY));
  } catch {
    return null;
  }
}

function validateBasicInfo(draft) {
  const errors = {};
  if (!draft.name.trim()) errors.name = "Vui lòng nhập tên sách.";
  if (!draft.level) errors.level = "Vui lòng chọn level.";
  return errors;
}

function validateStep(draft, currentStep) {
  if (currentStep === 1) return validateBasicInfo(draft);
  if (currentStep === 2) {
    const hasSystemCover = draft.cover.type === "system" && isKnownSystemCoverKey(draft.cover.key);
    const hasCustomCover = draft.cover.type === "custom" && draft.coverFile instanceof File;
    if (!hasSystemCover && !hasCustomCover) {
      return { cover: "Vui lòng chọn một ảnh bìa hợp lệ." };
    }
  }
  if (currentStep === 3 && !draft.deckIds.length) {
    return { deckIds: "Vui lòng chọn ít nhất một bộ flashcard." };
  }
  return {};
}

export default function CreateBookWizard() {
  const navigate = useNavigate();
  const [storedWizard] = useState(readStoredWizard);
  const [step, setStep] = useState(storedWizard?.currentStep || 1);
  const [draft, setDraft] = useState(storedWizard?.draft || INITIAL_BOOK_DRAFT);
  const [errors, setErrors] = useState({});
  const [decks, setDecks] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const stepRef = useRef(step);
  const dirtyRef = useRef(false);
  const mountedRef = useRef(false);
  const coverPreviewUrlRef = useRef(draft.coverPreviewUrl || "");

  const isDirty = useMemo(() => isBookDraftDirty(draft), [draft]);
  const stepSummary = useMemo(
    () => ({ ...draft, levelLabel: bookLevelLabel(draft.level) }),
    [draft],
  );
  const stepErrors = useMemo(() => validateStep(draft, step), [draft, step]);
  const canContinue = !Object.keys(stepErrors).length;

  useEffect(() => {
    stepRef.current = step;
    dirtyRef.current = isDirty;
  }, [isDirty, step]);

  useEffect(() => () => {
    if (coverPreviewUrlRef.current) URL.revokeObjectURL(coverPreviewUrlRef.current);
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(BOOK_DRAFT_STORAGE_KEY, serializeBookDraft(draft, step));
    } catch {
      // Storage can be unavailable in private browsing; the in-memory wizard still works.
    }
  }, [draft, step]);

  useEffect(() => {
    if (!mountedRef.current) {
      mountedRef.current = true;
      window.history.replaceState(
        { ...window.history.state, createBookWizard: true, createBookStep: step },
        "",
        window.location.href,
      );
      return undefined;
    }
    window.history.pushState(
      { ...window.history.state, createBookWizard: true, createBookStep: step },
      "",
      window.location.href,
    );
    return undefined;
  }, [step]);

  useEffect(() => {
    const handlePopState = () => {
      if (stepRef.current > 1) {
        setStep((current) => Math.max(1, current - 1));
        setErrors({});
        return;
      }
      if (!dirtyRef.current || window.confirm("Bạn có muốn hủy bản nháp tạo sách không?")) {
        try {
          sessionStorage.removeItem(BOOK_DRAFT_STORAGE_KEY);
        } catch {
          // Ignore unavailable storage.
        }
        navigate("/");
      } else {
        window.history.pushState(
          { ...window.history.state, createBookWizard: true, createBookStep: 1 },
          "",
          window.location.href,
        );
      }
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [navigate]);

  useEffect(() => {
    if (step !== 4 || !draft.deckIds.length) return undefined;
    const knownIds = new Set(decks.map((deck) => Number(deck.id)));
    const missingDeckIds = draft.deckIds.filter((deckId) => !knownIds.has(Number(deckId)));
    if (!missingDeckIds.length) return undefined;
    let active = true;
    Promise.all(missingDeckIds.map((deckId) => api.get(`decks/${deckId}/`)))
      .then((responses) => {
        if (active) setDecks((current) => appendPageResults(current, responses.map((response) => response.data)));
      })
      .catch(() => { if (active) setDecks((current) => current); });
    return () => { active = false; };
  }, [decks, draft.deckIds, step]);

  const changeDraft = (patch) => {
    let nextPatch = patch;
    if (Object.prototype.hasOwnProperty.call(patch, "coverFile")) {
      if (coverPreviewUrlRef.current) URL.revokeObjectURL(coverPreviewUrlRef.current);
      const previewUrl = patch.coverFile && typeof URL.createObjectURL === "function"
        ? URL.createObjectURL(patch.coverFile)
        : "";
      coverPreviewUrlRef.current = previewUrl;
      nextPatch = { ...patch, coverPreviewUrl: previewUrl };
    }
    setDraft((current) => updateBookDraft(current, nextPatch));
    setErrors((current) => {
      const next = { ...current };
      if (patch.name !== undefined && patch.name.trim()) delete next.name;
      if (patch.level !== undefined && patch.level) delete next.level;
      if (patch.cover !== undefined) delete next.cover;
      return next;
    });
  };

  const blurField = (field) => {
    const nextDraft = field === "name"
      ? { ...draft, name: draft.name.trim() }
      : draft;
    if (nextDraft !== draft) setDraft(nextDraft);
    const nextErrors = validateBasicInfo(nextDraft);
    setErrors((current) => ({ ...current, ...(nextErrors[field] ? { [field]: nextErrors[field] } : {}) }));
  };

  const clearDraft = () => {
    if (coverPreviewUrlRef.current) {
      URL.revokeObjectURL(coverPreviewUrlRef.current);
      coverPreviewUrlRef.current = "";
    }
    try {
      sessionStorage.removeItem(BOOK_DRAFT_STORAGE_KEY);
    } catch {
      // Ignore unavailable storage.
    }
  };

  const cancel = () => {
    if (isDirty && !window.confirm("Bạn có muốn hủy bản nháp tạo sách không?")) return;
    clearDraft();
    navigate("/");
  };

  const back = () => {
    if (step === 1) {
      cancel();
      return;
    }
    setErrors({});
    setStep((current) => current - 1);
  };

  const next = () => {
    const nextDraft = step === 1
      ? { ...draft, name: draft.name.trim() }
      : draft;
    const nextErrors = validateStep(nextDraft, step);
    if (Object.keys(nextErrors).length) {
      setErrors(nextErrors);
      return;
    }
    if (nextDraft !== draft) setDraft(nextDraft);
    setErrors({});
    setStep((current) => Math.min(4, current + 1));
  };

  const submit = async () => {
    setSubmitting(true);
    setSubmitError("");
    try {
      const book = await createBook(draft);
      clearDraft();
      navigate(`/books/${book.id}?source=library`);
    } catch (error) {
      const data = error?.response?.data;
      setSubmitError(data?.detail || data?.error || data?.deck_ids || "Không thể tạo sách lúc này. Vui lòng thử lại.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="create-book-page" data-dirty={isDirty ? "true" : "false"}>
      <div className="create-book-shell">
        <header className="create-book-header">
          <button type="button" className="create-book-header-back" onClick={back} aria-label="Quay lại">
            <FaArrowLeft aria-hidden="true" />
            <span>Quay lại</span>
          </button>
          <div className="create-book-header-copy">
            <h1>Tạo sách <span aria-hidden="true">🌸</span></h1>
            <p>Tạo sách từ các bộ thẻ flashcard của bạn</p>
          </div>
        </header>

        <nav className="create-book-progress" aria-label="Tiến trình tạo sách">
          <span className="create-book-progress-mobile">Bước {step}/4</span>
          <div className="create-book-progress-track">
            {STEP_LABELS.map((label, index) => {
              const value = index + 1;
              const status = value === step ? "is-current" : value < step ? "is-complete" : "";
              return (
                <div className={`create-book-progress-item ${status}`} key={label} aria-current={value === step ? "step" : undefined}>
                  <span className="create-book-progress-dot">{value}</span>
                  <span className="create-book-progress-label">{label}</span>
                </div>
              );
            })}
          </div>
        </nav>

        {step === 1 ? (
          <BasicInfoStep draft={draft} errors={errors} onChange={changeDraft} onBlur={blurField} />
        ) : step === 2 ? (
          <BookCoverStep draft={draft} errors={errors} onChange={changeDraft} />
        ) : step === 3 ? (
          <BookDeckStep draft={draft} errors={errors} onChange={changeDraft} onDecksChange={setDecks} />
        ) : (
          <BookReviewStep draft={draft} decks={decks} />
        )}

        <div className="create-book-actions">
          <button type="button" className="create-book-cancel" onClick={step === 1 ? cancel : back}>
            {step === 1 ? "Hủy" : "Quay lại"}
          </button>
          {submitError && <p className="create-book-error" role="alert">{submitError}</p>}
          <button
            type="button"
            className="create-book-next"
            onClick={step === 4 ? submit : next}
            disabled={submitting || (step < 4 && !canContinue)}
          >
            {submitting ? "Đang tạo…" : step === 4 ? "Tạo sách" : "Tiếp tục"}
            {step < 4 && <FaArrowRight aria-hidden="true" />}
          </button>
        </div>
        <output className="create-book-sr-only" aria-label="Bản nháp sách">{stepSummary.name}</output>
      </div>
    </main>
  );
}
