import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { FaCheckCircle } from "react-icons/fa";

import api from "../lib/api";
import useJapaneseSpeech from "../hooks/useJapaneseSpeech";
import {
  AnswerFeedback,
  AnswerGrid,
  ContinueButton,
  QuestionCard,
  QuizHeader,
  QuizScreen,
} from "./quiz/QuizShell";

const CHOICE_TYPES = new Set([
  "multiple_choice",
  "reading_multiple_choice",
  "reading_to_kanji",
]);

const JAPANESE_TEXT = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]/;

function questionInstruction(type, ambiguityMode = "", safeWritten = false) {
  if (type === "reading_multiple_choice") return "Chọn Hiragana đúng";
  if (type === "reading_to_kanji") return "Chọn chữ Kanji phù hợp";
  if (type === "reading") return "Nhập Hiragana";
  if (ambiguityMode === "fallback_written_kanji")
    return "Nhập chữ Kanji phù hợp";
  if (safeWritten) return "Câu hỏi nghĩa";
  if (type === "written") return "Nhập nghĩa phù hợp";
  return "Từ này có nghĩa là gì?";
}

function isK2HSafeWrittenFallback(question) {
  return Boolean(
    question?.question_type === "written" &&
      question?.direction === "front_to_back" &&
      question?.ambiguity_mode === "fallback_written_reading" &&
      Array.isArray(question?.choices) &&
      question.choices.length === 0,
  );
}

export default function LearnSession() {
  const { deckId, sessionId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const returnTo = location.state?.returnTo || null;
  const readOnly = location.state?.readOnly === true;
  const [session, setSession] = useState(location.state?.session || null);
  const [deck, setDeck] = useState(location.state?.deck || null);
  const [question, setQuestion] = useState(location.state?.question || null);
  const [answer, setAnswer] = useState("");
  const [feedback, setFeedback] = useState(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [showExit, setShowExit] = useState(false);
  const [selectedChoiceId, setSelectedChoiceId] = useState(null);
  const [hintOpen, setHintOpen] = useState(false);
  const submittingRef = useRef(false);
  const retryRef = useRef(null);
  const {
    isSupported: speechSupported,
    speakingId,
    speak,
    stop: stopSpeech,
  } = useJapaneseSpeech();

  const loadQuestion = useCallback(async () => {
    setLoading(true);
    setError("");
    setFeedback(null);
    setAnswer("");
    setSelectedChoiceId(null);
    setHintOpen(false);
    stopSpeech();
    retryRef.current = loadQuestion;
    try {
      const response = await api.get(`learn-sessions/${sessionId}/question/`);
      if (response.data?.session_complete) {
        setSession(response.data.session);
        setQuestion(null);
      } else {
        setQuestion(response.data);
      }
    } catch {
      setQuestion(null);
      setError("Không thể tải câu hỏi. Vui lòng thử lại.");
    } finally {
      setLoading(false);
    }
  }, [sessionId, stopSpeech]);

  useEffect(() => {
    let active = true;
    const initialize = async () => {
      setLoading(true);
      if (location.state?.questionPrefetched && location.state?.session) {
        setLoading(false);
        return;
      }
      try {
        const sessionResponse = await api.get(`learn-sessions/${sessionId}/`);
        if (!active) return;
        setSession(sessionResponse.data);
        if (!location.state?.deck) {
          const deckResponse = await api.get(
            `decks/${sessionResponse.data.deck_id || deckId}/`,
          );
          if (active) setDeck(deckResponse.data);
        }
        if (active) await loadQuestion();
      } catch {
        if (active) {
          setError("Không thể tải phiên học. Vui lòng thử lại.");
          setLoading(false);
        }
      }
    };
    initialize();
    return () => {
      active = false;
    };
  }, [deckId, sessionId, location.state, loadQuestion]);

  const sendRequest = useCallback(
    async (url, payload) => {
      if (submittingRef.current) return;
      submittingRef.current = true;
      setSubmitting(true);
      setError("");
      const retry = () => sendRequest(url, payload);
      retryRef.current = retry;
      try {
        const response = await api.post(url, payload);
        if (response.data?.session) setSession(response.data.session);
        setFeedback(response.data);
      } catch (requestError) {
        if (requestError.response?.status === 409) {
          retryRef.current = loadQuestion;
          await loadQuestion();
          return;
        }
        setError(
          requestError.response?.data?.detail ||
            "Không thể gửi câu trả lời. Vui lòng thử lại.",
        );
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
    },
    [loadQuestion],
  );

  const chooseAnswer = useCallback(
    (choiceId) => {
      if (!question || feedback) return;
      if (question.hint_required && !hintOpen) return;
      setSelectedChoiceId(choiceId);
      const opaqueChoice = question.choices.some(
        (choice) => choice.choice_id === choiceId,
      );
      sendRequest(
        `learn-sessions/${sessionId}/answer/`,
        opaqueChoice
          ? { question_id: question.id, selected_choice_id: choiceId }
          : { question_id: question.id, selected_card_id: choiceId },
      );
    },
    [feedback, hintOpen, question, sendRequest, sessionId],
  );

  const submitWritten = useCallback(() => {
    if (!question || feedback || !answer.trim()) return;
    sendRequest(`learn-sessions/${sessionId}/answer/`, {
      question_id: question.id,
      answer,
    });
  }, [answer, feedback, question, sendRequest, sessionId]);

  const skip = () => {
    if (!question || feedback) return;
    sendRequest(`learn-sessions/${sessionId}/skip/`, {});
  };

  const pauseAndLeave = async () => {
    if (submittingRef.current) return;
    try {
      await api.post(`learn-sessions/${sessionId}/pause/`, {});
      navigate(`/decks/${deckId}/learn`, { state: { deck, returnTo, readOnly } });
    } catch {
      setShowExit(false);
      setError("Không thể tạm dừng phiên học.");
    }
  };

  const startAllAgain = async () => {
    if (!window.confirm("Bắt đầu lại với toàn bộ thẻ?")) return;
    try {
      const response = await api.post(`decks/${deckId}/learn-sessions/`, {
        scope: "all",
        direction: session.direction,
        question_types: session.question_types,
        limit: "all",
      });
      navigate(`/decks/${deckId}/learn/session/${response.data.id}`, {
        state: { deck, session: response.data, returnTo, readOnly },
      });
    } catch {
      setError("Không thể bắt đầu phiên học mới.");
    }
  };

  const relearnUnfinished = async () => {
    try {
      const response = await api.post(
        `learn-sessions/${sessionId}/relearn/`,
        {},
      );
      navigate(`/decks/${deckId}/learn/session/${response.data.id}`, {
        state: { deck, session: response.data, returnTo, readOnly },
      });
    } catch {
      setError("Không thể tạo phiên cho phần chưa làm chủ.");
    }
  };

  useEffect(() => {
    const onKeyDown = (event) => {
      const target = event.target;
      const isTyping =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.isContentEditable;
      if (event.key === "Escape" && !isTyping) {
        event.preventDefault();
        setShowExit(true);
        return;
      }
      if (feedback && event.key === "Enter" && !isTyping) {
        event.preventDefault();
        loadQuestion();
        return;
      }
      if (
        isTyping ||
        feedback ||
        submitting ||
        (question?.hint_required && !hintOpen) ||
        !CHOICE_TYPES.has(question?.question_type)
      )
        return;
      const letterIndex = ["a", "b", "c", "d"].indexOf(event.key.toLowerCase());
      const index = letterIndex >= 0 ? letterIndex : Number(event.key) - 1;
      if (index >= 0 && index < question.choices.length) {
        event.preventDefault();
        chooseAnswer(
          question.choices[index].choice_id ?? question.choices[index].card_id,
        );
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [chooseAnswer, feedback, hintOpen, loadQuestion, question, submitting]);

  const mastered = session?.mastered_cards || 0;
  const score = session?.correct_answers || 0;
  const streak = session?.current_streak || 0;
  const total = session?.total_cards || 0;
  const learning = session?.learning_cards || 0;
  const remaining =
    session?.remaining_cards ?? Math.max(0, total - mastered - learning);
  const completed = session?.status === "completed";
  const currentPosition = Math.min(total || 1, mastered + learning + 1);
  const isChoiceQuestion = CHOICE_TYPES.has(question?.question_type);
  const isSafeWrittenFallback = isK2HSafeWrittenFallback(question);
  const promptCanSpeak = Boolean(
    question &&
      speechSupported &&
      !isSafeWrittenFallback &&
      JAPANESE_TEXT.test(question.prompt_snapshot),
  );
  const isReadingToKanji = question?.question_type === "reading_to_kanji";
  const hintContent = isReadingToKanji
    ? question?.hint_snapshot || question?.example_snapshot || ""
    : "";
  const hintAvailable = isReadingToKanji
    ? (question?.hint_available ?? Boolean(hintContent))
    : false;
  const hintLocked = Boolean(
    isReadingToKanji && question?.hint_required && !hintOpen,
  );

  return (
    <QuizScreen className="learn-quiz-page">
      <QuizHeader
        onClose={() => setShowExit(true)}
        score={score}
        streak={streak}
        current={currentPosition}
        total={total || 1}
        progress={total ? Math.min(total, mastered + learning) / total : 0}
        status={deck?.title || "Phiên học"}
      />
      <div
        className="quiz-session-summary"
        aria-label="Tiến độ phiên học"
      >
        <span>Đã làm chủ: {mastered}</span>
        <span>Đang học: {learning}</span>
        <span>Còn lại: {remaining}</span>
      </div>

      {loading && (
        <div
          className="rounded-2xl border border-slate-200 bg-white p-12 text-center text-slate-600 shadow-sm"
          role="status"
        >
          Đang tải câu hỏi…
        </div>
      )}

      {!loading && error && (
        <div
          role="alert"
          className="rounded-2xl border border-red-200 bg-red-50 p-6 text-red-800"
        >
          <p>{error}</p>
          <button
            type="button"
            onClick={() => retryRef.current?.()}
            className="mt-4 min-h-11 rounded-xl bg-red-700 px-5 font-bold text-white"
          >
            Thử lại
          </button>
        </div>
      )}

      {!loading && completed && !question && (
        <section className="rounded-3xl border border-emerald-200 bg-white p-7 text-center shadow-sm sm:p-10">
          <FaCheckCircle
            className="mx-auto text-5xl text-emerald-600"
            aria-hidden="true"
          />
          <h1 className="mt-5 text-3xl font-extrabold text-slate-900">
            Hoàn thành phiên học
          </h1>
          <p className="mt-2 text-lg text-slate-600">
            {mastered} thẻ đã làm chủ
          </p>
          <div className="mt-7 flex flex-col justify-center gap-3 sm:flex-row">
            {learning + remaining > 0 && (
              <button
                type="button"
                onClick={relearnUnfinished}
                className="min-h-12 rounded-xl bg-blue-600 px-5 font-bold text-white"
              >
                Học phần chưa làm chủ
              </button>
            )}
            <button
              type="button"
              onClick={startAllAgain}
              className="min-h-12 rounded-xl border border-slate-300 px-5 font-bold text-slate-700"
            >
              Học lại tất cả
            </button>
          </div>
        </section>
      )}

      {!loading && question && !completed && (
        <>
          <QuestionCard
            eyebrow={questionInstruction(
              question.question_type,
              question.ambiguity_mode,
              isSafeWrittenFallback,
            )}
            description={
              isSafeWrittenFallback
                ? "Cách đọc của từ này chưa thể xác minh, hãy nhập nghĩa phù hợp."
                : null
            }
            prompt={question.prompt_snapshot}
            lang={JAPANESE_TEXT.test(question.prompt_snapshot) ? "ja" : "und"}
            detail={
              !isReadingToKanji &&
              (question.hint_snapshot || question.example_snapshot) ? (
                <>
                  <span className="quiz-detail-label">
                    {question.hint_snapshot ? "Gợi ý" : "Câu ví dụ"}
                  </span>
                  <span>
                    {question.hint_snapshot || question.example_snapshot}
                  </span>
                </>
              ) : null
            }
            hint={hintAvailable ? hintContent : null}
            hintLabel={question.hint_snapshot ? "Gợi ý" : "Câu ví dụ"}
            hintOpen={hintOpen}
            hintRequired={Boolean(question.hint_required)}
            onToggleHint={() => setHintOpen((current) => !current)}
            canSpeak={promptCanSpeak}
            isSpeaking={speakingId === question.id}
            onSpeak={() =>
              speak({ id: question.id, text: question.prompt_snapshot })
            }
          />

          {isChoiceQuestion ? (
            <AnswerGrid
              choices={question.choices}
              questionType={question.question_type}
              selectedId={selectedChoiceId}
              correctId={feedback?.correct_choice_id}
              correctText={feedback?.correct_answer}
              feedback={feedback}
              disabled={submitting || hintLocked}
              onChoose={chooseAnswer}
            />
          ) : !feedback ? (
            <div className="quiz-written">
              <label htmlFor="learn-answer">
                {isSafeWrittenFallback
                  ? "Nhập nghĩa"
                  : question.question_type === "reading"
                  ? "Nhập Hiragana"
                  : question.ambiguity_mode === "fallback_written_kanji"
                    ? "Nhập Kanji"
                    : "Nhập đáp án"}
              </label>
              <input
                id="learn-answer"
                autoFocus
                value={answer}
                onChange={(event) => setAnswer(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    submitWritten();
                  }
                }}
                disabled={submitting}
                placeholder={
                  isSafeWrittenFallback
                    ? "Nhập nghĩa của từ"
                    : question.question_type === "reading"
                    ? "Nhập cách đọc Hiragana"
                    : question.ambiguity_mode === "fallback_written_kanji"
                      ? "Nhập chữ Kanji"
                      : "Nhập một nghĩa đúng"
                }
              />
              <ContinueButton
                onClick={submitWritten}
                loading={submitting}
                disabled={!answer.trim()}
              >
                Trả lời
              </ContinueButton>
            </div>
          ) : null}

          {!feedback && (
            <button
              type="button"
              onClick={skip}
              disabled={submitting}
              className="quiz-secondary-action"
            >
              Không biết
            </button>
          )}
          <AnswerFeedback
            feedback={feedback}
            reading={
              question.question_type === "reading_to_kanji"
                ? feedback?.reading || question.prompt_snapshot
                : null
            }
            meaning={
              question.question_type === "reading_to_kanji"
                ? feedback?.meaning
                : null
            }
          />
          {feedback && (
            <ContinueButton onClick={loadQuestion} loading={loading} />
          )}
        </>
      )}

      {showExit && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="exit-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl"
          >
            <h2
              id="exit-title"
              className="text-xl font-extrabold text-slate-900"
            >
              Thoát phiên học?
            </h2>
            <p className="mt-2 text-slate-600">
              Tiến độ đã trả lời sẽ được giữ lại để bạn tiếp tục sau.
            </p>
            <div className="mt-6 flex flex-col gap-3 sm:flex-row-reverse">
              <button
                type="button"
                onClick={pauseAndLeave}
                className="min-h-12 rounded-xl bg-blue-600 px-5 font-bold text-white"
              >
                Tạm dừng và thoát
              </button>
              <button
                type="button"
                onClick={() => setShowExit(false)}
                className="min-h-12 rounded-xl border border-slate-300 px-5 font-bold text-slate-700"
              >
                Tiếp tục học
              </button>
            </div>
          </div>
        </div>
      )}
    </QuizScreen>
  );
}
