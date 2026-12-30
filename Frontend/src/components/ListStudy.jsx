import {
  createElement,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  FaArrowLeft,
  FaBook,
  FaBookOpen,
  FaClipboardCheck,
  FaColumns,
  FaEye,
  FaEyeSlash,
  FaGraduationCap,
  FaListUl,
  FaStop,
  FaVolumeUp,
} from "react-icons/fa";

import api from "../lib/api";
import {
  canHideColumn,
  LIST_STUDY_COLUMNS_KEY,
  readStoredColumnVisibility,
  sanitizeColumnVisibility,
} from "../lib/listStudyColumns";
import useJapaneseSpeech from "../hooks/useJapaneseSpeech";
import "./ListStudy.css";

const COLUMN_DEFINITIONS = [
  {
    key: "kanji",
    label: "Kanji",
    desktopWeight: 0.8,
  },
  {
    key: "hiragana",
    label: "Hiragana",
    desktopWeight: 1,
  },
  {
    key: "meaning",
    label: "Nghĩa",
    desktopWeight: 1.5,
  },
];

function readStoredColumns() {
  try {
    const storage = typeof window === "undefined" ? null : window.localStorage;
    return readStoredColumnVisibility(storage);
  } catch {
    return readStoredColumnVisibility(null);
  }
}

function normalizedText(value) {
  return String(value ?? "").trim();
}

function displayValue(value) {
  return normalizedText(value) || "—";
}

function useMobileListLayout() {
  const query = "(max-width: 767px)";
  const getMatches = () =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(query).matches;
  const [isMobile, setIsMobile] = useState(getMatches);

  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return undefined;
    }
    const media = window.matchMedia(query);
    const update = () => setIsMobile(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);

  return isMobile;
}

function LoadingState() {
  return (
    <main className="list-study-page list-study-state-page" aria-busy="true">
      <section className="list-study-loading" role="status" aria-live="polite">
        <span className="sr-only">Đang tải danh sách từ vựng…</span>
        {Array.from({ length: 4 }, (_, index) => (
          <span className="list-study-skeleton" key={index} aria-hidden="true">
            <i />
            <b />
            <em />
          </span>
        ))}
      </section>
    </main>
  );
}

function ErrorState({ isOffline, onRetry, onBack }) {
  return (
    <main className="list-study-page list-study-state-page">
      <section className="list-study-error" role="alert">
        <span className="list-study-state-icon" aria-hidden="true">
          <FaBookOpen />
        </span>
        <h1>Không thể tải danh sách từ.</h1>
        <p>
          {isOffline
            ? "Không có kết nối mạng. Hãy kiểm tra kết nối rồi thử lại."
            : "Đã xảy ra lỗi khi tải dữ liệu. Vui lòng thử lại."}
        </p>
        <div>
          <button type="button" onClick={onRetry}>
            Thử lại
          </button>
          <button type="button" onClick={onBack}>
            Về thư viện
          </button>
        </div>
      </section>
    </main>
  );
}

function MobileDeckHeader({ deck, cardCount, onBack }) {
  return (
    <header className="list-study-hero">
      <div className="list-study-page-title">
        <button
          type="button"
          onClick={onBack}
          className="list-study-back"
          aria-label="Quay lại chi tiết bộ thẻ"
        >
          <FaArrowLeft aria-hidden="true" />
        </button>
        <span>Chi tiết bộ thẻ</span>
      </div>

      <div className="list-study-summary">
        <span className="list-study-title-icon" aria-hidden="true">
          <FaBookOpen />
          <i>✿</i>
        </span>
        <div className="list-study-title-copy">
          <p className="list-study-kicker">Học dạng danh sách</p>
          <h1 title={deck?.title}>{deck?.title}</h1>
          <span className="list-study-card-count">
            <i aria-hidden="true">✿</i>
            {cardCount} thẻ trong phiên học
          </span>
        </div>
      </div>
      <img
        className="list-study-sakura-branch"
        src="/assets/sakura-branch.webp"
        alt=""
        aria-hidden="true"
      />
    </header>
  );
}

function StudyModeSelector({ deck, onOpenDeck, navigate, returnTo, readOnly }) {
  const modes = [
    {
      label: "Thẻ ghi nhớ",
      icon: FaBook,
      onClick: onOpenDeck,
    },
    {
      label: "Học",
      icon: FaGraduationCap,
      onClick: () =>
        navigate(`/decks/${deck.id}/learn`, {
          state: { deck, returnTo, readOnly },
        }),
    },
    {
      label: "Học dạng danh sách",
      icon: FaListUl,
      current: true,
    },
    {
      label: "Kiểm tra",
      icon: FaClipboardCheck,
      onClick: () =>
        navigate(`/decks/${deck.id}/test`, {
          state: { deck, returnTo, readOnly },
        }),
    },
  ];

  return (
    <nav aria-label="Chế độ học" className="list-study-mode-tabs">
      {modes.map(({ label, icon, current, onClick }) => (
        <button
          key={label}
          type="button"
          aria-current={current ? "page" : undefined}
          onClick={onClick}
        >
          {createElement(icon, { "aria-hidden": true })}
          <span>{label}</span>
        </button>
      ))}
    </nav>
  );
}

function VocabularyToolbar({
  visibleColumns,
  onToggleColumn,
}) {
  return (
    <section
      className="list-study-toolbar"
      aria-labelledby="column-controls-title"
    >
      <div className="list-study-toolbar-heading">
        <div>
          <h2 id="column-controls-title">
            <span aria-hidden="true">✿</span>
            Danh sách từ
          </h2>
        </div>
      </div>

      <div className="list-study-toggles">
        {COLUMN_DEFINITIONS.map(({ key, label }) => {
          const isVisible = visibleColumns[key];
          const isLastVisible =
            isVisible && !canHideColumn(key, visibleColumns);
          return (
            <button
              key={key}
              type="button"
              role="switch"
              aria-checked={isVisible}
              aria-label={`Hiển thị cột ${label}`}
              data-last-visible={isLastVisible ? "true" : undefined}
              title={
                isLastVisible ? "Cần hiển thị ít nhất một cột." : undefined
              }
              className={isVisible ? "is-visible" : ""}
              onClick={() => onToggleColumn(key)}
            >
              {isVisible ? (
                key === "kanji" ? (
                  <span className="list-study-kanji-symbol" aria-hidden="true">
                    漢
                  </span>
                ) : (
                  <FaEye aria-hidden="true" />
                )
              ) : (
                <FaEyeSlash aria-hidden="true" />
              )}
              <span>{label}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

const AudioButton = memo(function AudioButton({
  disabled,
  isSpeaking,
  label,
  title,
  onClick,
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-disabled={disabled}
      title={title}
      disabled={disabled}
      className={`list-study-speech-button ${isSpeaking ? "is-speaking" : ""}`}
      onClick={onClick}
    >
      {isSpeaking ? (
        <FaStop aria-hidden="true" />
      ) : (
        <FaVolumeUp aria-hidden="true" />
      )}
      {isSpeaking && (
        <span className="list-study-sound-wave" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
      )}
    </button>
  );
});

const VocabularyListItem = memo(function VocabularyListItem({
  card,
  index,
  isSpeaking,
  isSupported,
  visibleColumns,
  onSpeech,
}) {
  const kanji = normalizedText(card?.front_content);
  const hiragana = normalizedText(card?.front_reading);
  const pronunciation = hiragana || kanji;
  const accessibleTerm = kanji || hiragana;
  const speechKey = card?.id ?? `card-${index}`;
  const speechDisabled = !pronunciation || !isSupported;
  const label = pronunciation
    ? `${isSpeaking ? "Dừng phát âm từ" : "Phát âm từ"} ${accessibleTerm}`
    : "Không có nội dung tiếng Nhật để phát âm";
  const title =
    !isSupported && pronunciation
      ? "Thiết bị này không hỗ trợ phát âm."
      : label;
  const hasPrimary = visibleColumns.kanji || visibleColumns.hiragana;

  return (
    <article
      className={[
        "list-study-card",
        !hasPrimary ? "without-primary" : "",
        !visibleColumns.meaning ? "without-meaning" : "",
      ]
        .filter(Boolean)
        .join(" ")}
      data-speaking={isSpeaking ? "true" : "false"}
      data-testid="vocabulary-card"
    >
      <span className="list-study-card-index" aria-label={`Từ số ${index + 1}`}>
        {index + 1}
      </span>
      {hasPrimary && (
        <div className="list-study-card-primary">
          {visibleColumns.kanji && (
            <strong lang="ja">{displayValue(card?.front_content)}</strong>
          )}
          {visibleColumns.hiragana && (
            <span lang="ja">{displayValue(card?.front_reading)}</span>
          )}
        </div>
      )}
      {visibleColumns.meaning && (
        <p className="list-study-card-meaning">
          {displayValue(card?.back_content)}
        </p>
      )}
      <AudioButton
        disabled={speechDisabled}
        isSpeaking={isSpeaking}
        label={label}
        title={title}
        onClick={() => onSpeech(speechKey, pronunciation)}
      />
    </article>
  );
});

function MobileVocabularyList({
  cards,
  speakingId,
  isSupported,
  visibleColumns,
  onSpeech,
}) {
  return (
    <section className="list-study-mobile-list" aria-label="Danh sách từ vựng">
      {cards.map((card, index) => {
        const speechKey = card?.id ?? `card-${index}`;
        return (
          <VocabularyListItem
            key={speechKey}
            card={card}
            index={index}
            isSpeaking={speakingId === speechKey}
            isSupported={isSupported}
            visibleColumns={visibleColumns}
            onSpeech={onSpeech}
          />
        );
      })}
    </section>
  );
}

function DesktopVocabularyTable({
  activeColumns,
  cards,
  speakingId,
  isSupported,
  visibleColumns,
  onSpeech,
}) {
  const totalWeight = activeColumns.reduce(
    (total, column) => total + column.desktopWeight,
    0,
  );

  return (
    <div className="list-study-scroll">
      <table className="list-study-table" aria-label="Danh sách từ vựng">
        <colgroup>
          <col className="list-study-index-col" />
          {activeColumns.map((column) => (
            <col
              key={column.key}
              className={`list-study-content-col list-study-${column.key}-col`}
              style={{
                "--list-col-desktop": `${(column.desktopWeight / totalWeight) * 100}%`,
              }}
            />
          ))}
        </colgroup>
        <thead className="list-study-table-header">
          <tr>
            <th scope="col" aria-label="Số thứ tự">
              #
            </th>
            {activeColumns.map(({ key, label }) => (
              <th key={key} scope="col">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="list-study-table-body">
          {cards.map((card, index) => {
            const kanji = normalizedText(card?.front_content);
            const hiragana = normalizedText(card?.front_reading);
            const pronunciation = hiragana || kanji;
            const accessibleTerm = kanji || hiragana;
            const speechKey = card?.id ?? `card-${index}`;
            const isSpeaking = speakingId === speechKey;
            const speechDisabled = !pronunciation || !isSupported;
            const label = pronunciation
              ? `${isSpeaking ? "Dừng phát âm từ" : "Phát âm từ"} ${accessibleTerm}`
              : "Không có nội dung tiếng Nhật để phát âm";
            const title =
              !isSupported && pronunciation
                ? "Thiết bị này không hỗ trợ phát âm."
                : label;

            return (
              <tr
                key={speechKey}
                className="list-study-row"
                data-speaking={isSpeaking ? "true" : "false"}
              >
                <th className="list-study-index" scope="row">
                  {index + 1}
                </th>
                {visibleColumns.kanji && (
                  <td className="list-study-cell list-study-kanji-cell">
                    <span lang="ja">{displayValue(card?.front_content)}</span>
                    <AudioButton
                      disabled={speechDisabled}
                      isSpeaking={isSpeaking}
                      label={label}
                      title={title}
                      onClick={() => onSpeech(speechKey, pronunciation)}
                    />
                  </td>
                )}
                {visibleColumns.hiragana && (
                  <td
                    className="list-study-cell list-study-reading-cell"
                    lang="ja"
                  >
                    {displayValue(card?.front_reading)}
                  </td>
                )}
                {visibleColumns.meaning && (
                  <td className="list-study-cell list-study-meaning-cell">
                    {displayValue(card?.back_content)}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function EmptyState({ onAdd }) {
  return (
    <section className="list-study-empty">
      <span className="list-study-empty-petals" aria-hidden="true">
        ✿ · ✿
      </span>
      <FaBookOpen aria-hidden="true" />
      <h2>Bộ thẻ chưa có từ vựng.</h2>
      <button type="button" onClick={onAdd}>
        Thêm từ vựng
      </button>
    </section>
  );
}

export default function ListStudy() {
  const { deckId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const isMobile = useMobileListLayout();
  const routeDeck = location.state?.deck || null;
  const hasMatchingRouteDeck = Boolean(
    routeDeck && String(routeDeck.id) === String(deckId),
  );
  const readOnly = location.state?.readOnly === true;
  const [fetchResult, setFetchResult] = useState({
    deckId: null,
    deck: null,
    error: "",
  });
  const [requestVersion, setRequestVersion] = useState(0);
  const [visibleColumns, setVisibleColumns] = useState(readStoredColumns);
  const [snackbar, setSnackbar] = useState(null);

  const showSnackbar = useCallback((message) => {
    setSnackbar({ id: Date.now(), message });
  }, []);

  const { isSupported, speakingId, speak } = useJapaneseSpeech({
    onError: () => showSnackbar("Không thể phát âm thanh. Vui lòng thử lại."),
  });
  const hasCurrentFetchResult = String(fetchResult.deckId) === String(deckId);
  const deck = hasMatchingRouteDeck
    ? routeDeck
    : hasCurrentFetchResult
      ? fetchResult.deck
      : null;
  const isLoading = !hasMatchingRouteDeck && !hasCurrentFetchResult;
  const loadError = hasCurrentFetchResult ? fetchResult.error : "";

  useEffect(() => {
    if (hasMatchingRouteDeck) return undefined;

    let active = true;
    api
      .get(`decks/${deckId}/`)
      .then((response) => {
        if (active) {
          setFetchResult({ deckId, deck: response.data, error: "" });
        }
      })
      .catch(() => {
        if (active) {
          setFetchResult({
            deckId,
            deck: null,
            error: "Không thể tải danh sách từ.",
          });
        }
      });
    return () => {
      active = false;
    };
  }, [deckId, hasMatchingRouteDeck, requestVersion]);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        LIST_STUDY_COLUMNS_KEY,
        JSON.stringify(visibleColumns),
      );
    } catch {
      // Giao diện vẫn hoạt động trong phiên nếu storage bị chặn.
    }
  }, [visibleColumns]);

  useEffect(() => {
    if (!snackbar) return undefined;
    const timeout = window.setTimeout(() => setSnackbar(null), 2800);
    return () => window.clearTimeout(timeout);
  }, [snackbar]);

  const activeColumns = useMemo(
    () => COLUMN_DEFINITIONS.filter(({ key }) => visibleColumns[key]),
    [visibleColumns],
  );

  const toggleColumn = useCallback(
    (key) => {
      setVisibleColumns((current) => {
        if (current[key] && !canHideColumn(key, current)) {
          showSnackbar("Cần hiển thị ít nhất một cột.");
          return current;
        }
        return sanitizeColumnVisibility({ ...current, [key]: !current[key] });
      });
    },
    [showSnackbar],
  );

  const handleSpeech = useCallback(
    (speechKey, pronunciation) => {
      speak({ id: speechKey, text: pronunciation });
    },
    [speak],
  );

  const returnToBook = location.state?.returnTo || "/";
  const leaveListStudy = useCallback(() => {
    if (!deck) {
      navigate("/");
      return;
    }
    navigate(returnToBook, { replace: true });
  }, [deck, navigate, returnToBook]);
  const openFlashcards = useCallback(() => {
    if (!deck) {
      navigate("/");
      return;
    }
    navigate("/study", {
      state: { deck, readOnly, returnTo: returnToBook },
    });
  }, [deck, navigate, readOnly, returnToBook]);

  const retry = useCallback(() => {
    setFetchResult({ deckId: null, deck: null, error: "" });
    setRequestVersion((value) => value + 1);
  }, []);

  if (isLoading) return <LoadingState />;

  if (loadError) {
    return (
      <ErrorState
        isOffline={
          typeof navigator !== "undefined" && navigator.onLine === false
        }
        onRetry={retry}
        onBack={() => navigate("/")}
      />
    );
  }

  const cards = Array.isArray(deck?.cards) ? deck.cards : [];

  if (deck && normalizedText(deck.front_lang).toLowerCase() !== "japanese") {
    return (
      <main className="list-study-page list-study-state-page">
        <section
          className="list-study-error list-study-unavailable"
          role="status"
        >
          <span className="list-study-state-icon" aria-hidden="true">
            <FaBookOpen />
          </span>
          <h1>Chế độ này dành cho bộ thẻ tiếng Nhật</h1>
          <p>Hãy chọn một bộ thẻ có ngôn ngữ mặt trước là Tiếng Nhật.</p>
          <div>
            <button type="button" onClick={leaveListStudy}>
              Quay lại bộ thẻ
            </button>
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="list-study-page">
      <div className="list-study-shell">
        <MobileDeckHeader
          deck={deck}
          cardCount={cards.length}
          onBack={leaveListStudy}
        />

        <StudyModeSelector
          deck={deck}
          onOpenDeck={openFlashcards}
          navigate={navigate}
          returnTo={returnToBook}
          readOnly={readOnly}
        />

        <VocabularyToolbar
          visibleColumns={visibleColumns}
          onToggleColumn={toggleColumn}
        />

        {!cards.length ? (
          <EmptyState onAdd={leaveListStudy} />
        ) : (
          <>
            {!isSupported && (
              <p className="list-study-speech-note" role="status">
                Thiết bị này không hỗ trợ phát âm.
              </p>
            )}
            {isMobile ? (
              <MobileVocabularyList
                cards={cards}
                speakingId={speakingId}
                isSupported={isSupported}
                visibleColumns={visibleColumns}
                onSpeech={handleSpeech}
              />
            ) : (
              <DesktopVocabularyTable
                activeColumns={activeColumns}
                cards={cards}
                speakingId={speakingId}
                isSupported={isSupported}
                visibleColumns={visibleColumns}
                onSpeech={handleSpeech}
              />
            )}
          </>
        )}
      </div>

      {snackbar && (
        <div
          key={snackbar.id}
          className="list-study-snackbar"
          role="status"
          aria-live="polite"
        >
          {snackbar.message}
        </div>
      )}
    </main>
  );
}
