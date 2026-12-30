import React from "react";
import {
  FaArrowLeft,
  FaCheck,
  FaCheckCircle,
  FaFire,
  FaLightbulb,
  FaTimes,
  FaTimesCircle,
  FaVolumeUp,
} from "react-icons/fa";

import "./QuizShell.css";
import { getAnswerLayout } from "./quizLayout";

const LETTERS = ["A", "B", "C", "D", "E", "F", "G", "H"];

export function QuizScreen({ children, className = "" }) {
  return (
    <main className={`quiz-screen ${className}`}>
      <div className="quiz-shell">{children}</div>
    </main>
  );
}

export function QuizHeader({
  onClose,
  closeLabel = "Thoát",
  score = 0,
  streak = 0,
  current = 1,
  total = 1,
  progress = 0,
  status,
}) {
  const percentage = Math.min(100, Math.max(0, progress * 100));
  const streakLevel =
    streak <= 0
      ? "idle"
      : streak === 1
        ? "warm"
        : streak <= 3
          ? "hot"
          : streak <= 5
            ? "blazing"
            : "inferno";
  return (
    <header className="quiz-header" aria-label={status || "Trạng thái bài học"}>
      {status && (
        <span className="sr-only" aria-live="polite">
          {status}
        </span>
      )}
      <button
        type="button"
        className="quiz-close"
        onClick={onClose}
        aria-label={closeLabel}
      >
        <FaArrowLeft aria-hidden="true" />
        <span>{closeLabel}</span>
      </button>
      <div className="quiz-stat quiz-score" aria-live="polite">
        <span>Điểm</span>
        <strong key={score} className={score > 0 ? "is-earned" : ""}>
          {score}
        </strong>
      </div>
      <div className="quiz-streak" aria-label={`Chuỗi đúng ${streak}`}>
        <span
          className={`${streak > 0 ? "is-active " : ""}streak-${streakLevel}`}
          data-streak-level={streakLevel}
        >
          <FaFire aria-hidden="true" />
        </span>
        <strong>{streak}</strong>
        <small>Chuỗi</small>
      </div>
      <div className="quiz-stat quiz-count">
        <span>Câu hỏi</span>
        <strong>
          {current}/{total}
        </strong>
      </div>
      <div
        className="quiz-progress"
        role="progressbar"
        aria-label="Tiến độ câu hỏi"
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={Math.round(percentage)}
      >
        <span style={{ width: `${percentage}%` }} />
      </div>
    </header>
  );
}

export function QuestionCard({
  eyebrow,
  description,
  prompt,
  detail,
  hint,
  hintLabel = "Gợi ý",
  hintOpen = false,
  hintRequired = false,
  onToggleHint,
  lang = "und",
  canSpeak = false,
  isSpeaking = false,
  onSpeak,
  children,
}) {
  const hintId = React.useId();
  const hintToggleLabel = hintOpen ? "Ẩn gợi ý" : "Xem gợi ý";
  const promptLength = String(prompt || "").length;
  const size =
    promptLength <= 4 ? "large" : promptLength <= 18 ? "medium" : "small";
  return (
    <section className={`quiz-question-card ${hint ? "has-hint" : ""}`}>
      {hint && (
        <button
          type="button"
          className={`quiz-hint-toggle ${hintOpen ? "is-open" : ""} ${hintRequired ? "is-required" : ""}`}
          onClick={onToggleHint}
          aria-label={hintToggleLabel}
          title={hintToggleLabel}
          aria-expanded={hintOpen}
          aria-controls={hintId}
        >
          <FaLightbulb aria-hidden="true" />
          {hintRequired && <span className="quiz-hint-dot" aria-hidden="true" />}
        </button>
      )}
      <p className="quiz-eyebrow">{eyebrow}</p>
      {description && (
        <p className="quiz-question-description">{description}</p>
      )}
      <h1 className={`quiz-prompt quiz-prompt-${size}`} lang={lang}>
        {prompt}
      </h1>
      {detail && <div className="quiz-question-detail">{detail}</div>}
      {hintRequired && !hintOpen && (
        <p className="quiz-hint-required-message">
          Mở gợi ý để phân biệt các từ đồng âm
        </p>
      )}
      {hint && (
        <div
          id={hintId}
          className={`quiz-hint-region ${hintOpen ? "is-open" : ""}`}
          aria-hidden={!hintOpen}
        >
          <div className="quiz-hint-region-inner">
            <div className="quiz-question-detail">
              <span className="quiz-detail-label">{hintLabel}</span>
              <span>{hint}</span>
            </div>
          </div>
        </div>
      )}
      {canSpeak && (
        <button
          type="button"
          className={`quiz-speech ${isSpeaking ? "is-speaking" : ""}`}
          onClick={onSpeak}
          aria-label={isSpeaking ? "Dừng phát âm" : "Phát âm câu hỏi"}
        >
          <FaVolumeUp aria-hidden="true" />
        </button>
      )}
      {children}
    </section>
  );
}

export function AnswerGrid({
  choices,
  questionType,
  selectedId,
  correctId,
  correctText,
  feedback,
  disabled,
  onChoose,
}) {
  const layout = getAnswerLayout(choices, questionType);
  return (
    <div className={`quiz-answers quiz-answers-${layout}`} data-layout={layout}>
      {choices.map((choice, index) => {
        const id =
          choice.choice_id ?? choice.card_id ?? choice.id ?? choice.value;
        const selected = selectedId === id;
        const isCorrect =
          Boolean(feedback) &&
          (correctId
            ? String(id) === String(correctId)
            : String(choice.text) === String(correctText));
        const isIncorrect = Boolean(feedback) && selected && !isCorrect;
        const state = isCorrect
          ? "correct"
          : isIncorrect
            ? "incorrect"
            : selected
              ? "selected"
              : "idle";
        return (
          <button
            key={`${id}-${index}`}
            type="button"
            className={`quiz-answer is-${state}`}
            aria-label={`${index + 1}. ${choice.text}`}
            aria-pressed={selected}
            disabled={disabled || Boolean(feedback)}
            onClick={() => onChoose(id)}
          >
            <span className="quiz-answer-badge" aria-hidden="true">
              {LETTERS[index]}
            </span>
            <span className="quiz-answer-text">{choice.text}</span>
            {isCorrect && (
              <FaCheck className="quiz-answer-icon" aria-label="Đáp án đúng" />
            )}
            {isIncorrect && (
              <FaTimes
                className="quiz-answer-icon"
                aria-label="Đáp án đã chọn sai"
              />
            )}
          </button>
        );
      })}
    </div>
  );
}

export function AnswerFeedback({
  feedback,
  reading,
  meaning,
}) {
  if (!feedback) return null;
  return (
    <section
      className={`quiz-feedback ${feedback.is_correct ? "is-correct" : "is-incorrect"}`}
      aria-live="polite"
    >
      <div className="quiz-feedback-title">
        {feedback.is_correct ? (
          <FaCheckCircle aria-hidden="true" />
        ) : (
          <FaTimesCircle aria-hidden="true" />
        )}
        <strong>{feedback.is_correct ? "Chính xác" : "Chưa chính xác"}</strong>
      </div>
      <dl>
        <div>
          <dt>Đáp án</dt>
          <dd>{feedback.correct_answer}</dd>
        </div>
        {reading && (
          <div>
            <dt>Cách đọc</dt>
            <dd>{reading}</dd>
          </div>
        )}
        {meaning && (
          <div>
            <dt>Nghĩa</dt>
            <dd>{meaning}</dd>
          </div>
        )}
      </dl>
    </section>
  );
}

export function ContinueButton({
  onClick,
  loading = false,
  disabled = false,
  children = "Tiếp tục",
}) {
  return (
    <div className="quiz-continue-wrap">
      <button
        type="button"
        className="quiz-continue"
        onClick={onClick}
        disabled={loading || disabled}
      >
        {loading ? "Đang tải…" : children}
      </button>
    </div>
  );
}
