import React, {
  useState,
  useEffect,
  useRef,
  useCallback,
  useMemo,
} from "react";
import api from "../lib/api";
import { getAccessToken } from "../lib/authSession";
import { getUploadWarning } from "../lib/uploadWarnings";
import { useLocation, useNavigate } from "react-router-dom";
import {
  FaCloudUploadAlt,
  FaSpinner,
  FaPlus,
  FaTrash,
  FaMagic,
  FaKeyboard,
  FaSave,
  FaRandom,
  FaArrowLeft,
  FaLayerGroup,
  FaEdit,
  FaLanguage,
  FaCheck,
  FaTimes,
  FaImage,
  FaChevronDown,
  FaBook,
  FaGraduationCap,
  FaListUl,
  FaClipboardCheck,
} from "react-icons/fa";
import Flashcard from "./Flashcard";
import "./StudyMode.css";
import useIsPhoneInteraction from "../hooks/useIsPhoneInteraction";
import LanguageSelect from "./LanguageSelect";
import LevelSelect from "./LevelSelect";
import BulkImportModal from "./BulkImportModal";
import {
  Carousel,
  CarouselContent,
  CarouselItem,
  CarouselNext,
  CarouselPrevious,
} from "./ui/carousel";

const LANGUAGES = [
  { value: "English", label: "Tiếng Anh" },
  { value: "Vietnamese", label: "Tiếng Việt" },
  { value: "Japanese", label: "Tiếng Nhật" },
  { value: "Korean", label: "Tiếng Hàn" },
  { value: "Chinese", label: "Tiếng Trung" },
  { value: "French", label: "Tiếng Pháp" },
];

const JAPANESE_LEVELS = [
  { value: "alphabet", label: "Bảng chữ cái" },
  { value: "n5", label: "JLPT N5" },
  { value: "n4", label: "JLPT N4" },
  { value: "n3", label: "JLPT N3" },
  { value: "n2", label: "JLPT N2" },
  { value: "n1", label: "JLPT N1" },
];

const MAX_FILES = 10;
const STUDY_GUIDE_SESSION_KEY = "webhocngonngu:flashcard-guide-shown";

export default function CreateDeck({
  initialDeck: providedInitialDeck = null,
  readOnly = false,
  returnTo = null,
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const isPhoneInteraction = useIsPhoneInteraction();
  const initialDeck = providedInitialDeck || location.state?.deck || null;
  const isReadOnly = readOnly || location.state?.readOnly === true;
  const returnPath = location.state?.returnTo || returnTo || "/";

  const [activeTab, setActiveTab] = useState("ai");
  const [title, setTitle] = useState(initialDeck ? initialDeck.title : "");
  const [isLoading, setIsLoading] = useState(false);
  const [aiQueueMessage, setAiQueueMessage] = useState("");
  const [isSavingProgress, setIsSavingProgress] = useState(false);
  const [result, setResult] = useState(initialDeck);
  const [studyMode, setStudyMode] = useState(!!initialDeck);

  const [frontLang, setFrontLang] = useState(
    initialDeck ? initialDeck.front_lang : "Japanese",
  );
  const [backLang, setBackLang] = useState(
    initialDeck ? initialDeck.back_lang : "Vietnamese",
  );
  const [deckLevel, setDeckLevel] = useState(
    initialDeck?.level && initialDeck.level !== "unclassified"
      ? initialDeck.level
      : "n5",
  );
  const usesJapanese = frontLang === "Japanese" || backLang === "Japanese";

  const [useFuriganaFront, setUseFuriganaFront] = useState(true);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [carouselApi, setCarouselApi] = useState(null);
  const flashcardRefs = useRef([]);
  const [progressByCard, setProgressByCard] = useState({});
  const [sessionCardIds, setSessionCardIds] = useState(null);
  const [studyFilter, setStudyFilter] = useState("all");
  const progressRequestInFlight = useRef(false);
  const deferredUnknownCardIds = useRef([]);
  const [showStudyGuide, setShowStudyGuide] = useState(false);
  const studyGuideShown = useRef(false);

  // --- THAY ĐỔI: Lưu nhiều file thay vì 1 file ---
  const [files, setFiles] = useState([]);

  const [manualCards, setManualCards] = useState([
    { front: "", reading: "", back: "" },
    { front: "", reading: "", back: "" },
    { front: "", reading: "", back: "" },
  ]);
  const [bulkImportOpen, setBulkImportOpen] = useState(false);
  const [manualMessage, setManualMessage] = useState("");

  const allCards = useMemo(() => result?.cards || [], [result?.cards]);
  const sessionCards = sessionCardIds
    ? sessionCardIds
        .map((cardId) => allCards.find((card) => card.id === cardId))
        .filter(Boolean)
    : allCards;
  const currentCard = sessionCards[currentIndex];
  const isSessionComplete =
    sessionCardIds !== null && sessionCards.length === 0;
  const knownCards = allCards.filter(
    (card) => progressByCard[card.id] === "known",
  );
  const unknownCards = allCards.filter(
    (card) => progressByCard[card.id] === "unknown",
  );
  const unreviewedCardCount = Math.max(
    0,
    allCards.length - knownCards.length - unknownCards.length,
  );
  const currentProgressPercent = sessionCards.length
    ? ((currentIndex + 1) / sessionCards.length) * 100
    : 0;

  useEffect(() => {
    if (location.state?.deck) {
      setResult(location.state.deck);
      setStudyMode(true);
      setTitle(location.state.deck.title);
      setSessionCardIds(null);
    }
  }, [location]);

  useEffect(() => {
    if (!result?.id || !getAccessToken()) return;
    let active = true;
    api.getDeduped
      ? api.getDeduped(`decks/${result.id}/progress/`)
      : api
          .get(`decks/${result.id}/progress/`)
          .then((response) => {
            if (active) setProgressByCard(response.data.cards || {});
          })
          .catch(() => {
            if (active) alert("Không thể tải tiến độ đã lưu.");
          });
    return () => {
      active = false;
    };
  }, [result?.id]);

  useEffect(() => {
    const isMobileViewport =
      isPhoneInteraction ||
      (typeof window !== "undefined" &&
        typeof window.matchMedia === "function" &&
        window.matchMedia("(max-width: 767px)").matches);

    if (
      !result ||
      !studyMode ||
      !getAccessToken() ||
      !isMobileViewport ||
      studyGuideShown.current
    ) {
      return;
    }

    try {
      if (window.sessionStorage.getItem(STUDY_GUIDE_SESSION_KEY) === "1") {
        studyGuideShown.current = true;
        return;
      }
      window.sessionStorage.setItem(STUDY_GUIDE_SESSION_KEY, "1");
    } catch {
      // Nếu trình duyệt chặn sessionStorage, ref vẫn ngăn popup lặp lại
      // trong vòng đời hiện tại của màn hình.
    }

    studyGuideShown.current = true;
    setShowStudyGuide(true);
  }, [isPhoneInteraction, result, studyMode]);

  useEffect(() => {
    if (!showStudyGuide) return undefined;

    const previousOverflow = document.body.style.overflow;
    const closeOnEscape = (event) => {
      if (event.key === "Escape") setShowStudyGuide(false);
    };

    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", closeOnEscape);

    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [showStudyGuide]);

  useEffect(() => {
    if (!carouselApi) return;
    const onSelect = () => {
      setCurrentIndex(carouselApi.selectedScrollSnap());
      flashcardRefs.current.forEach((ref) => ref?.resetFlip());
    };
    carouselApi.on("select", onSelect);
    carouselApi.on("reInit", onSelect);
    return () => {
      carouselApi.off("select", onSelect);
      carouselApi.off("reInit", onSelect);
    };
  }, [carouselApi]);

  const handleShuffle = () => {
    if (!result?.cards) return;
    const shuffled = [...result.cards].sort(() => Math.random() - 0.5);
    setResult({ ...result, cards: shuffled });
    flashcardRefs.current = [];
    carouselApi?.scrollTo(0);
  };

  const startSession = (cardIds = null, filter = "all") => {
    setSessionCardIds(cardIds || allCards.map((card) => card.id));
    deferredUnknownCardIds.current = [];
    setStudyFilter(filter);
    setCurrentIndex(0);
    flashcardRefs.current = [];
    carouselApi?.scrollTo(0);
  };

  const startSessionForFilter = (filter) => {
    // Status filters always start from the whole deck. The active queue may
    // have removed mastered cards, but those cards must remain re-learnable.
    const sourceCards = allCards;
    if (filter === "unreviewed") {
      const ids = sourceCards
        .filter(
          (card) => !["known", "unknown"].includes(progressByCard[card.id]),
        )
        .map((card) => card.id);
      if (!ids.length) {
        alert("ChÆ°a cÃ³ tháº» chÆ°a Ä‘Ã¡nh giÃ¡.");
        setStudyFilter("all");
        return;
      }
      startSession(ids, filter);
      return;
    }
    startSessionForKnownFilter(filter);
  };

  const startSessionForKnownFilter = (filter) => {
    if (filter === "all") {
      startSession();
      return;
    }
    const sourceCards = allCards;
    const ids = sourceCards
      .filter((card) => progressByCard[card.id] === filter)
      .map((card) => card.id);
    if (!ids.length) {
      alert(
        filter === "known"
          ? "Chưa có thẻ đã thuộc."
          : "Chưa có thẻ chưa thuộc.",
      );
      setStudyFilter("all");
      return;
    }
    startSession(ids, filter);
  };

  const handleStudyFilterChange = (event) => {
    startSessionForFilter(event.target.value);
  };

  const handleProgress = useCallback(
    async (selectedStatus) => {
      if (
        !currentCard?.id ||
        isSavingProgress ||
        progressRequestInFlight.current
      )
        return;
      progressRequestInFlight.current = true;
      setIsSavingProgress(true);
      try {
        const response = await api.post(`cards/${currentCard.id}/progress/`, {
          status: selectedStatus,
        });
        const nextStatus = response.data.status;
        const nextProgress = {
          ...progressByCard,
          [currentCard.id]: nextStatus,
        };
        const currentQueue = sessionCardIds || allCards.map((card) => card.id);
        const remainingQueue = currentQueue.filter(
          (_, index) => index !== currentIndex,
        );
        let nextQueue = remainingQueue;

        if (nextStatus === "unknown") {
          if (studyFilter === "known") {
            // Finish the selected known cards first, then merge misses into
            // the middle of the remaining deck-wide review queue.
            deferredUnknownCardIds.current = [
              ...new Set([...deferredUnknownCardIds.current, currentCard.id]),
            ];
          } else if (
            remainingQueue.length &&
            !remainingQueue.includes(currentCard.id)
          ) {
            // In-session spaced repetition: revisit a missed card after
            // roughly half of the currently pending cards.
            const middle = Math.ceil(remainingQueue.length / 2);
            nextQueue = [
              ...remainingQueue.slice(0, middle),
              currentCard.id,
              ...remainingQueue.slice(middle),
            ];
          }
        }

        if (!nextQueue.length && ["known", "unknown"].includes(studyFilter)) {
          const remainingCards = allCards.filter(
            (card) => nextProgress[card.id] !== "known",
          );
          const deferred = [
            ...new Set([
              ...deferredUnknownCardIds.current,
              ...(nextStatus === "unknown" ? [currentCard.id] : []),
            ]),
          ];
          const otherCards = remainingCards.filter(
            (card) => !deferred.includes(card.id),
          );
          const middle = Math.ceil(otherCards.length / 2);
          const deferredCards = deferred.filter((cardId) =>
            remainingCards.some((card) => card.id === cardId),
          );
          const continuationQueue = [
            ...otherCards.slice(0, middle).map((card) => card.id),
            ...deferredCards,
            ...otherCards.slice(middle).map((card) => card.id),
          ];

          if (
            continuationQueue.length > 1 ||
            continuationQueue[0] !== currentCard.id
          ) {
            nextQueue = continuationQueue;
            deferredUnknownCardIds.current = [];
            setStudyFilter("all");
          }
        }

        setProgressByCard(nextProgress);
        setSessionCardIds(nextQueue);
        const nextIndex = Math.min(
          currentIndex,
          Math.max(nextQueue.length - 1, 0),
        );
        setCurrentIndex(nextIndex);
        if (nextQueue.length) {
          window.requestAnimationFrame(() =>
            carouselApi?.scrollTo(nextIndex, true),
          );
        }
      } catch {
        alert("Không thể lưu lựa chọn. Hãy thử lại.");
      } finally {
        progressRequestInFlight.current = false;
        setIsSavingProgress(false);
      }
    },
    [
      allCards,
      carouselApi,
      currentCard,
      currentIndex,
      isSavingProgress,
      progressByCard,
      sessionCardIds,
      studyFilter,
    ],
  );

  const handlePhoneCardNavigation = useCallback(
    (direction) => {
      if (!carouselApi) return;
      if (direction === "next") carouselApi.scrollNext();
      else carouselApi.scrollPrev();
    },
    [carouselApi],
  );

  const handleResetProgress = async () => {
    if (!result?.id || !window.confirm("Đặt lại tiến độ của bộ thẻ này?"))
      return;
    try {
      await api.delete(`decks/${result.id}/progress/`);
      setProgressByCard({});
      startSession();
    } catch {
      alert("Không thể đặt lại tiến độ. Hãy thử lại.");
    }
  };

  useEffect(() => {
    const handleKeyDown = (event) => {
      const target = event.target;
      if (
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.isContentEditable ||
        !studyMode ||
        isSessionComplete
      ) {
        return;
      }
      if (event.code === "Space" || event.key === " ") {
        event.preventDefault();
        flashcardRefs.current[currentIndex]?.toggleFlip();
      } else if (event.key === "1") {
        event.preventDefault();
        handleProgress("unknown");
      } else if (event.key === "2") {
        event.preventDefault();
        handleProgress("known");
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [studyMode, isSessionComplete, currentIndex, handleProgress]);

  const handleAddCardToResult = () =>
    setResult({
      ...result,
      cards: [
        ...result.cards,
        { front_content: "", front_reading: "", back_content: "" },
      ],
    });

  const handleRemoveCardFromResult = (idx) => {
    const n = [...result.cards];
    n.splice(idx, 1);
    setResult({ ...result, cards: n });
  };

  const handleEditResult = (idx, f, v) => {
    const n = [...result.cards];
    n[idx][f] = v;
    setResult({ ...result, cards: n });
  };

  const handleUpdateDeck = async () => {
    if (isReadOnly) return;
    setIsLoading(true);
    try {
      const res = await api.put(`decks/${result.id}/`, {
        title: result.title,
        cards: result.cards,
      });
      alert("Đã lưu cập nhật!");
      setResult(res.data);
      setStudyMode(true);
    } catch {
      alert("Lỗi cập nhật!");
    } finally {
      setIsLoading(false);
    }
  };

  const handleFileChange = (e) => {
    const selectedFiles = Array.from(e.target.files);

    if (files.length + selectedFiles.length > MAX_FILES) {
      alert(`Chỉ được tải tối đa ${MAX_FILES} file!`);
      return;
    }

    setFiles([...files, ...selectedFiles]);
  };

  // --- HÀM XÓA FILE ---
  const removeFile = (index) => {
    const newFiles = files.filter((_, i) => i !== index);
    setFiles(newFiles);
  };

  // --- HÀM TẠO DECK TỪ AI (CẬP NHẬT) ---
  const handleCreateAI = async (e) => {
    e.preventDefault();
    if (files.length === 0 || !title) {
      return alert("Thiếu tên hoặc file!");
    }

    setIsLoading(true);
    setAiQueueMessage("");

    const formData = new FormData();
    formData.append("title", title);
    formData.append("front_lang", frontLang);
    formData.append("back_lang", backLang);
    if (usesJapanese) formData.append("level", deckLevel);
    formData.append("furigana_front", useFuriganaFront);
    formData.append("furigana_back", false);
    formData.append("ai_provider", "queued");

    // Thêm tất cả file vào FormData với key là 'files'
    files.forEach((file) => {
      formData.append("files", file);
    });

    try {
      const res = await api.post("decks/create-ai/", formData);
      if (res.status === 202 && res.data.job_id) {
        setAiQueueMessage(
          `VNI đang chờ xử lý (vị trí ${res.data.queue_position || 1}).`,
        );
        for (let attempt = 0; attempt < 180; attempt += 1) {
          await new Promise((resolve) => window.setTimeout(resolve, 2000));
          const job = await api.get(`decks/ai-jobs/${res.data.job_id}/`);
          if (job.data.status === "succeeded" && job.data.deck) {
            setResult(job.data.deck);
            setStudyMode(true);
            setAiQueueMessage("");
            return;
          }
          if (job.data.status === "failed") {
            throw new Error(job.data.error || "VNI không thể xử lý yêu cầu.");
          }
          setAiQueueMessage(
            job.data.status === "queued"
              ? `VNI đang chờ xử lý (vị trí ${job.data.queue_position || 1}).`
              : "VNI đang tạo bộ thẻ…",
          );
        }
        throw new Error(
          "Yêu cầu vẫn đang xử lý. Hãy mở lại thư viện sau ít phút.",
        );
      }
      const uploadWarning = getUploadWarning(res.data);
      if (uploadWarning) alert(uploadWarning);
      setResult(res.data);
      setStudyMode(true);
    } catch (err) {
      alert(
        "Lỗi tạo AI: " + (err.response?.data?.error || err.message || "Error"),
      );
    } finally {
      setIsLoading(false);
    }
  };

  const handleCreateManual = async () => {
    if (!title) return alert("Thiếu tên!");
    const valid = manualCards.filter(
      (c) =>
        c.front.trim() &&
        c.back.trim() &&
        (frontLang !== "Japanese" || c.reading?.trim()),
    );
    if (valid.length === 0) return alert("Nhập ít nhất 1 thẻ");
    setIsLoading(true);
    try {
      const res = await api.post("decks/create-manual/", {
        title,
        front_lang: frontLang,
        back_lang: backLang,
        ...(usesJapanese ? { level: deckLevel } : {}),
        cards: valid,
      });
      setResult(res.data);
      setStudyMode(true);
    } catch {
      alert("Lỗi tạo thủ công");
    } finally {
      setIsLoading(false);
    }
  };

  const handleManualInput = (i, f, v) => {
    const n = [...manualCards];
    n[i][f] = v;
    setManualCards(n);
  };

  const handleBulkImport = (cards, schema) => {
    const imported = cards.map((card) => ({
      front: card.front_content,
      reading: schema === "japanese" ? card.front_reading : "",
      back: card.back_content,
    }));
    setManualCards((current) => [...current, ...imported]);
    setFrontLang(schema === "japanese" ? "Japanese" : "English");
    setBulkImportOpen(false);
    setManualMessage(`Đã thêm ${imported.length} thẻ vào bộ thẻ.`);
  };

  const supportsListStudy = result?.front_lang === "Japanese";
  const japaneseLevelControl = usesJapanese ? (
    <div className="japanese-level-control block rounded-xl border border-indigo-100/80 bg-white/90 p-3 sm:p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/90">
      <LevelSelect
        value={deckLevel}
        onChange={setDeckLevel}
        ariaLabel="Trình độ JLPT"
      />
    </div>
  ) : null;

  return (
    <div
      className={`create-deck-page min-h-screen ${studyMode ? "study-mode bg-slate-50" : "bg-white"}`}
    >
      <div className="create-deck-content max-w-6xl mx-auto py-8 px-4">
        {/* Header */}
        <header
          className={`create-deck-appbar flex items-center justify-between mb-6 ${result && studyMode ? "study-header" : ""}`}
        >
          <div
            className={result && studyMode ? "study-header-main" : undefined}
          >
            {(() => {
              const isBookReturn = Boolean(
                (returnPath && (returnPath.includes("/books/") || returnPath.includes("source="))) ||
                (location.state?.returnTo && location.state.returnTo.includes("/books/")) ||
                (returnTo && returnTo.includes("/books/"))
              );
              const isCommunityReturn = Boolean(
                !isBookReturn &&
                (returnPath === "/community" || (returnPath && returnPath.startsWith("/community")))
              );
              const backLabel = isBookReturn ? "Sách" : isCommunityReturn ? "Cộng đồng" : "Thư viện";
              return (
                <button
                  type="button"
                  onClick={() =>
                    navigate(returnPath, { replace: true })
                  }
                  aria-label={`Quay lại ${backLabel}`}
                  className="study-back-button flex items-center gap-2 text-slate-600 hover:text-blue-600 transition"
                >
                  <FaArrowLeft aria-hidden="true" /> {backLabel}
                </button>
              );
            })()}
            {result && studyMode && (
              <div className="study-deck-summary mt-3 flex items-center gap-3">
                <div className="study-deck-icon flex h-10 w-10 items-center justify-center rounded-xl bg-blue-100 text-blue-700">
                  <FaLayerGroup aria-hidden="true" />
                </div>
                <div className="study-deck-copy">
                  <h1
                    title={result.title}
                    className="text-2xl font-extrabold tracking-tight text-slate-900"
                  >
                    {result.title}
                  </h1>
                  <p className="text-sm text-slate-500">
                    {sessionCards.length} thẻ trong phiên học
                  </p>
                </div>
              </div>
            )}
          </div>
          {result && studyMode && (
            <div className="study-header-actions flex gap-2">
              {getAccessToken() && (
                <div className="study-filter-control relative">
                  <FaLayerGroup
                    className="study-filter-leading pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500"
                    aria-hidden="true"
                  />
                  <select
                    aria-label="Chọn phần thẻ để học"
                    value={studyFilter}
                    onChange={handleStudyFilterChange}
                    className="study-filter-select cursor-pointer"
                  >
                    <option value="all">
                      Học lại tất cả · {allCards.length}
                    </option>
                    <option value="known">
                      Chỉ thẻ đã thuộc ·{" "}
                      {
                        allCards.filter(
                          (card) => progressByCard[card.id] === "known",
                        ).length
                      }
                    </option>
                    <option value="unknown">
                      Chỉ thẻ chưa thuộc ·{" "}
                      {
                        allCards.filter(
                          (card) => progressByCard[card.id] === "unknown",
                        ).length
                      }
                    </option>
                    <option value="unreviewed">
                      ChÆ°a Ä‘Ã¡nh giÃ¡ Â· {unreviewedCardCount}
                    </option>
                  </select>
                  <FaChevronDown
                    className="study-filter-chevron pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-slate-500"
                    aria-hidden="true"
                  />
                </div>
              )}
              <button
                onClick={handleShuffle}
                className="btn-secondary flex items-center gap-2"
              >
                <FaRandom /> Xáo trộn
              </button>
              {!isReadOnly && (
                <button
                  onClick={() => setStudyMode(false)}
                  className="btn-secondary flex items-center gap-2"
                >
                  <FaEdit /> Chỉnh sửa
                </button>
              )}
            </div>
          )}
        </header>

        {result && studyMode && (
          <nav
            aria-label="Chế độ học"
            className={`study-mode-tabs mb-6 grid grid-cols-2 gap-2 rounded-2xl border border-slate-200 bg-white p-2 shadow-sm ${supportsListStudy ? "sm:grid-cols-4" : "sm:grid-cols-3"}`}
          >
            <button
              type="button"
              aria-current="page"
              className="study-mode-tab is-active min-h-12 rounded-xl bg-blue-600 px-4 font-bold text-white"
            >
              <FaBook aria-hidden="true" />
              <span>Thẻ ghi nhớ</span>
            </button>
            <button
              type="button"
              onClick={() =>
                navigate(`/decks/${result.id}/learn`, {
                  state: {
                    deck: result,
                    returnTo: returnPath,
                    readOnly: isReadOnly,
                  },
                })
              }
              className="study-mode-tab min-h-12 rounded-xl px-4 font-bold text-slate-700 hover:bg-blue-50 hover:text-blue-700"
            >
              <FaGraduationCap aria-hidden="true" />
              <span>Học</span>
            </button>
            {supportsListStudy && (
              <button
                type="button"
                onClick={() =>
                  navigate(`/decks/${result.id}/list`, {
                    state: {
                      deck: result,
                      readOnly: isReadOnly,
                      returnTo: returnPath,
                    },
                  })
                }
                className="study-mode-tab min-h-12 rounded-xl px-4 font-bold text-slate-700 hover:bg-blue-50 hover:text-blue-700"
              >
                <FaListUl aria-hidden="true" />
                <span>Học dạng danh sách</span>
              </button>
            )}
            <button
              type="button"
              onClick={() =>
                navigate(`/decks/${result.id}/test`, {
                  state: {
                    deck: result,
                    returnTo: returnPath,
                    readOnly: isReadOnly,
                  },
                })
              }
              className="study-mode-tab min-h-12 rounded-xl px-4 font-bold text-slate-700 hover:bg-blue-50 hover:text-blue-700"
            >
              <FaClipboardCheck aria-hidden="true" />
              <span>Kiểm tra</span>
            </button>
          </nav>
        )}

        {!result && (
          <section className="create-deck-card mx-auto max-w-4xl overflow-hidden rounded-3xl border border-gray-100 bg-white shadow-xl animate-fade-in-up">
            <div className="create-deck-tabs flex border-b">
              <button
                type="button"
                onClick={() => setActiveTab("ai")}
                className={`tab-btn ${activeTab === "ai" ? "active" : ""}`}
              >
                <FaMagic /> AI Upload
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("manual")}
                className={`tab-btn ${activeTab === "manual" ? "active" : ""}`}
              >
                <FaKeyboard /> Thủ công
              </button>
            </div>
            <div className="create-deck-form p-6">
              <div className="mb-6">
                <label htmlFor="deck-title" className="label-bold">
                  Tên bộ thẻ{" "}
                  <span aria-hidden="true" className="text-red-600">
                    *
                  </span>
                </label>
                <input
                  id="deck-title"
                  className="input-field"
                  placeholder="VD: Từ vựng N3..."
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>

              {activeTab === "ai" ? (
                <form onSubmit={handleCreateAI}>
                  <section className="ai-provider-panel mb-4 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:mb-5">
                    <h3 className="text-sm font-extrabold text-slate-900">Nguồn tạo thẻ: VNI</h3>
                    <p className="mt-1 text-xs leading-5 text-slate-600">
                      Tệp được xử lý trong hàng đợi và có thể được gửi đến nhà cung cấp AI bên ngoài. Chỉ tải lên tài liệu bạn có quyền chia sẻ.
                    </p>
                  </section>
                  <section
                    className="deck-language-panel mb-6 space-y-4"
                    aria-label="Ngôn ngữ bộ thẻ"
                  >
                    <div className="space-y-4">
                      <div className="rounded-xl border border-blue-200 bg-blue-50 p-4">
                        <label
                          htmlFor="ai-front-language"
                          className="mb-1.5 flex items-center gap-2 text-sm font-bold text-blue-700"
                        >
                          <FaLanguage aria-hidden="true" /> Mặt trước
                        </label>
                        <LanguageSelect
                          id="ai-front-language"
                          ariaLabel="Ngôn ngữ mặt trước"
                          value={frontLang}
                          options={LANGUAGES}
                          onChange={setFrontLang}
                        />

                        {/* HIỂN THỊ NẾU BẤT KỲ MẶT NÀO LÀ TIẾNG NHẬT */}
                        {frontLang === "Japanese" && (
                          <label className="mt-2 flex min-h-11 cursor-pointer items-center gap-3 rounded-lg px-1 text-sm font-medium text-slate-700">
                            <div className="relative flex shrink-0 items-center">
                              <input
                                type="checkbox"
                                className="peer w-5 h-5 cursor-pointer appearance-none rounded border border-blue-400 checked:bg-blue-600 checked:border-blue-600 transition-all"
                                checked={useFuriganaFront}
                                onChange={(e) =>
                                  setUseFuriganaFront(e.target.checked)
                                }
                              />
                              <FaCheck className="absolute text-white text-xs opacity-0 peer-checked:opacity-100 top-1/2 left-1/2 transform -translate-x-1/2 -translate-y-1/2 pointer-events-none" />
                            </div>
                            <span className="select-none">
                              Thêm cách đọc Hiragana
                            </span>
                          </label>
                        )}
                      </div>
                      <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4">
                        <label
                          htmlFor="ai-back-language"
                          className="mb-1.5 flex items-center gap-2 text-sm font-bold text-emerald-700"
                        >
                          <FaLanguage aria-hidden="true" /> Mặt sau
                        </label>
                        <LanguageSelect
                          id="ai-back-language"
                          ariaLabel="Ngôn ngữ mặt sau"
                          value={backLang}
                          options={LANGUAGES}
                          onChange={setBackLang}
                        />
                      </div>
                      {japaneseLevelControl}
                    </div>
                  </section>

                  {/* --- UPLOAD BOX MỚI: HỖ TRỢ NHIỀU FILE --- */}
                  <section
                    className="upload-section mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3 sm:mb-5 sm:p-4"
                    aria-labelledby="upload-title"
                  >
                    <h2
                      id="upload-title"
                      className="text-sm font-extrabold text-slate-900"
                    >
                      Tài liệu
                    </h2>
                    <p className="mt-1 text-xs leading-5 text-slate-600">
                      PDF, Word hoặc ảnh · tối đa {MAX_FILES} tệp.
                    </p>
                    <div className="upload-box group relative mt-3 min-h-24 border border-dashed border-blue-300 bg-white p-3">
                      <input
                        type="file"
                        multiple
                        aria-label="Chọn tài liệu để tạo flashcard"
                        className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                        onChange={handleFileChange}
                        accept=".txt,.pdf,.docx,.jpg,.png,.jpeg"
                      />
                      <FaCloudUploadAlt className="text-5xl text-blue-500 mb-3 group-hover:scale-110 transition" />
                      <p className="text-blue-700 font-medium mb-2">
                        Kéo thả hoặc click để chọn file (Tối đa {MAX_FILES}{" "}
                        file)
                      </p>
                      <p className="text-sm text-gray-500">
                        Hỗ trợ: PDF, Word, Ảnh (JPG, PNG)
                      </p>
                    </div>
                  </section>

                  {/* Hiển thị danh sách file đã chọn */}
                  {files.length > 0 && (
                    <div className="mb-4 space-y-2">
                      <p className="text-sm font-bold text-gray-700 flex items-center gap-2">
                        <FaImage className="text-blue-500" />
                        Đã chọn {files.length}/{MAX_FILES} file:
                      </p>
                      <div className="max-h-60 overflow-y-auto space-y-2">
                        {files.map((file, idx) => (
                          <div
                            key={idx}
                            className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-2.5 transition"
                          >
                            <div className="flex items-center gap-3 flex-1 min-w-0">
                              <div className="flex-shrink-0">
                                {file.type.startsWith("image/") ? (
                                  <FaImage className="text-blue-500 text-lg" />
                                ) : (
                                  <FaCloudUploadAlt className="text-gray-500 text-lg" />
                                )}
                              </div>
                              <span className="truncate text-sm font-medium text-gray-700">
                                {file.name}
                              </span>
                              <span className="text-xs text-gray-400 flex-shrink-0">
                                ({(file.size / 1024).toFixed(1)} KB)
                              </span>
                            </div>
                            <button
                              type="button"
                              onClick={() => removeFile(idx)}
                              aria-label={`Xóa tệp ${file.name}`}
                              className="ml-2 flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full text-red-500 transition hover:bg-red-50 hover:text-red-700"
                              title="Xóa file"
                            >
                              <FaTimes />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={isLoading || files.length === 0}
                    className="btn-primary w-full mt-6"
                  >
                    {isLoading ? (
                      <>
                        <FaSpinner className="animate-spin" /> Đang xử lý{" "}
                        {files.length} file...
                      </>
                    ) : (
                      "Tạo bằng VNI"
                    )}
                  </button>
                  {aiQueueMessage && (
                    <p
                      role="status"
                      className="mt-3 rounded-lg bg-blue-50 p-3 text-sm font-medium text-blue-800"
                    >
                      {aiQueueMessage}
                    </p>
                  )}
                </form>
              ) : (
                /* MANUAL TAB GIỮ NGUYÊN */
                <div className="space-y-3">
                  <div className="manual-language-panel grid gap-3 rounded-xl border bg-slate-50 p-3 sm:grid-cols-2 sm:p-4">
                    <label>
                      <span className="mb-1 block text-sm font-bold">
                        Ngôn ngữ mặt trước
                      </span>
                      <LanguageSelect
                        id="manual-front-language"
                        ariaLabel="Ngôn ngữ mặt trước thủ công"
                        value={frontLang}
                        options={LANGUAGES}
                        onChange={setFrontLang}
                      />
                    </label>
                    <label>
                      <span className="mb-1 block text-sm font-bold">
                        Ngôn ngữ mặt sau
                      </span>
                      <LanguageSelect
                        id="manual-back-language"
                        ariaLabel="Ngôn ngữ mặt sau thủ công"
                        value={backLang}
                        options={LANGUAGES}
                        onChange={setBackLang}
                      />
                    </label>
                  </div>
                  {japaneseLevelControl}
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <p className="text-sm text-slate-600">
                      Nhập từng thẻ hoặc dán dữ liệu có cấu trúc.
                    </p>
                    <button
                      type="button"
                      onClick={() => setBulkImportOpen(true)}
                      className="min-h-11 rounded-lg border border-blue-300 px-4 font-bold text-blue-700 hover:bg-blue-50"
                    >
                      Nhập hàng loạt
                    </button>
                  </div>
                  {manualMessage && (
                    <p
                      role="status"
                      className="rounded-lg bg-emerald-50 p-3 text-emerald-800"
                    >
                      {manualMessage}
                    </p>
                  )}
                  <div className="manual-cards-list space-y-3">
                    {manualCards.map((c, i) => (
                      <div
                        key={i}
                        className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[auto_1fr_1fr_1fr_auto] sm:items-center"
                      >
                        <span className="py-3 px-2 font-bold text-gray-300">
                          {i + 1}
                        </span>
                        <input
                          className="input-field"
                          placeholder="Thuật ngữ"
                          value={c.front}
                          onChange={(e) =>
                            handleManualInput(i, "front", e.target.value)
                          }
                        />
                        {frontLang === "Japanese" && (
                          <input
                            className="input-field"
                            placeholder="Hiragana"
                            value={c.reading || ""}
                            onChange={(e) =>
                              handleManualInput(i, "reading", e.target.value)
                            }
                          />
                        )}
                        <input
                          className="input-field"
                          placeholder="Định nghĩa"
                          value={c.back}
                          onChange={(e) =>
                            handleManualInput(i, "back", e.target.value)
                          }
                        />
                        <button
                          onClick={() => {
                            const n = [...manualCards];
                            n.splice(i, 1);
                            setManualCards(n);
                          }}
                          className="text-red-400 hover:text-red-600 p-3"
                        >
                          <FaTrash />
                        </button>
                      </div>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setManualCards([
                        ...manualCards,
                        { front: "", reading: "", back: "" },
                      ]);
                    }}
                    className="btn-dashed w-full"
                  >
                    <FaPlus /> Thêm dòng
                  </button>
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={handleCreateManual}
                    className="btn-success w-full mt-4"
                  >
                    {isLoading ? (
                      <FaSpinner className="animate-spin" />
                    ) : (
                      <>
                        <FaSave /> Lưu bộ thẻ
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>
          </section>
        )}

        {/* PHẦN KẾT QUẢ HIỂN THỊ NHƯ CŨ (Rút gọn cho đỡ dài) */}
        {result && (
          <div className="animate-fade-in-up">
            {!studyMode ? (
              <div className="max-w-4xl mx-auto pb-20">
                {/* UI Edit Mode */}
                <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex items-center gap-2 flex-1 mr-4">
                    <FaLayerGroup className="text-blue-500 text-xl" />
                    <input
                      value={result.title}
                      onChange={(e) =>
                        setResult({ ...result, title: e.target.value })
                      }
                      className="text-2xl font-bold text-gray-800 bg-transparent border-b-2 border-transparent focus:border-blue-500 outline-none w-full"
                    />
                  </div>
                  <div className="flex flex-wrap gap-3 sm:justify-end">
                    <button
                      onClick={() => setStudyMode(true)}
                      className="btn-secondary"
                    >
                      Hủy
                    </button>
                    <button onClick={handleUpdateDeck} className="btn-success">
                      {isLoading ? (
                        <FaSpinner className="animate-spin" />
                      ) : (
                        <FaSave />
                      )}{" "}
                      Lưu thay đổi
                    </button>
                  </div>
                </div>
                <div className="space-y-3">
                  {result.cards.map((c, i) => (
                    <div
                      key={i}
                      className="relative flex items-center gap-2 rounded-lg border p-3 group/item"
                    >
                      <span className="py-3 px-2 font-bold text-gray-300">
                        {i + 1}
                      </span>
                      <input
                        className="flex-1 p-4 bg-transparent outline-none"
                        value={c.front_content}
                        placeholder="Thuật ngữ"
                        onChange={(e) =>
                          handleEditResult(i, "front_content", e.target.value)
                        }
                      />
                      <input
                        className="flex-1 border-l border-slate-200 p-4 pl-5 bg-transparent outline-none"
                        value={c.front_reading || ""}
                        placeholder="Hiragana"
                        lang="ja"
                        onChange={(e) =>
                          handleEditResult(i, "front_reading", e.target.value)
                        }
                      />
                      <input
                        className="flex-1 border-l border-slate-200 p-4 pl-5 bg-transparent outline-none"
                        value={c.back_content}
                        placeholder="Định nghĩa"
                        onChange={(e) =>
                          handleEditResult(i, "back_content", e.target.value)
                        }
                      />
                      <button
                        onClick={() => handleRemoveCardFromResult(i)}
                        className="absolute right-2 top-1/2 -translate-y-1/2 p-2 text-red-300 hover:text-red-600 opacity-0 group-hover/item:opacity-100 transition"
                      >
                        <FaTrash />
                      </button>
                    </div>
                  ))}
                </div>
                <button
                  onClick={handleAddCardToResult}
                  className="btn-dashed w-full mt-4 py-4"
                >
                  <FaPlus /> Thêm thẻ mới
                </button>
              </div>
            ) : (
              <div className="study-session-layout flex flex-col items-center min-h-[75vh] justify-center relative">
                {isSessionComplete ? (
                  <section className="study-complete-panel w-full max-w-2xl rounded-3xl bg-white p-8 text-center shadow-xl border border-green-100">
                    <h2 className="text-3xl font-bold text-green-700">
                      Hoàn thành phiên học
                    </h2>
                    <p className="mt-3 text-gray-600">
                      Đã đánh giá {sessionCards.length} thẻ
                    </p>
                    <div className="mt-6 grid grid-cols-3 gap-3 text-sm font-bold">
                      <div className="rounded-xl bg-green-50 p-3 text-green-700">
                        Thuộc: {knownCards.length}
                      </div>
                      <div className="rounded-xl bg-red-50 p-3 text-red-700">
                        Chưa thuộc: {unknownCards.length}
                      </div>
                      <div className="rounded-xl bg-blue-50 p-3 text-blue-700">
                        {sessionCards.length
                          ? Math.round(
                              (knownCards.length / sessionCards.length) * 100,
                            )
                          : 0}
                        % thuộc
                      </div>
                    </div>
                    <div className="mt-5 h-3 overflow-hidden rounded-full bg-gray-100">
                      <div
                        className="h-full bg-green-500 transition-all"
                        style={{
                          width: `${sessionCards.length ? (knownCards.length / sessionCards.length) * 100 : 0}%`,
                        }}
                      />
                    </div>
                    <div className="mt-8 flex flex-wrap justify-center gap-3">
                      <button
                        type="button"
                        onClick={() =>
                          startSession(
                            unknownCards.map((card) => card.id),
                            "unknown",
                          )
                        }
                        disabled={!unknownCards.length}
                        className="btn-secondary disabled:opacity-50"
                      >
                        Học lại thẻ chưa thuộc
                      </button>
                      <button
                        type="button"
                        onClick={() => startSession()}
                        className="btn-success"
                      >
                        Học lại tất cả
                      </button>
                      <button
                        type="button"
                        onClick={handleResetProgress}
                        className="btn-secondary"
                      >
                        Đặt lại tiến độ
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate("/")}
                        className="btn-secondary"
                      >
                        Quay lại thư viện
                      </button>
                    </div>
                  </section>
                ) : (
                  <>
                    <section
                      className="study-progress-panel w-full max-w-[760px] rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5"
                      aria-label="Tiến độ phiên học"
                    >
                      <div className="mb-3 flex items-center justify-between gap-3">
                        <span className="study-progress-count text-base font-extrabold text-slate-800">
                          {sessionCards.length ? currentIndex + 1 : 0} /{" "}
                          {sessionCards.length} thẻ
                        </span>
                        <span className="study-progress-label text-sm font-medium text-slate-500">
                          Tiến độ phiên học
                        </span>
                      </div>
                      <div className="h-3 w-full overflow-hidden rounded-full bg-slate-200">
                        <div
                          className="study-progress-fill h-full rounded-full bg-blue-600"
                          style={{ width: `${currentProgressPercent}%` }}
                        />
                      </div>
                      <div className="study-progress-statuses mt-4 flex flex-wrap gap-2 text-xs font-bold sm:text-sm">
                        <button
                          type="button"
                          onClick={() => startSessionForFilter("known")}
                          className="study-status-known cursor-pointer rounded-full bg-emerald-50 px-3 py-1.5 text-emerald-700 transition hover:bg-emerald-100"
                        >
                          Thuộc: {knownCards.length}
                        </button>
                        <button
                          type="button"
                          onClick={() => startSessionForFilter("unknown")}
                          className="study-status-unknown cursor-pointer rounded-full bg-rose-50 px-3 py-1.5 text-rose-700 transition hover:bg-rose-100"
                        >
                          Chưa thuộc: {unknownCards.length}
                        </button>
                        <button
                          type="button"
                          onClick={() => startSessionForFilter("unreviewed")}
                          className="study-status-unreviewed cursor-pointer rounded-full bg-slate-100 px-3 py-1.5 text-slate-600 transition hover:bg-slate-200"
                        >
                          Chưa đánh giá: {unreviewedCardCount}
                        </button>
                      </div>
                    </section>
                    {sessionCards.length ? (
                      <div className="study-card-area w-full max-w-[900px] px-1 sm:px-10 relative group">
                        <Carousel
                          setApi={setCarouselApi}
                          opts={{
                            align: "center",
                            loop: false,
                            // Flashcard tự phân biệt vuốt ngang và nhấn giữ để đánh dấu trên điện thoại.
                            watchDrag: !isPhoneInteraction,
                          }}
                          className={`w-full ${isPhoneInteraction ? "phone-swipe-carousel" : ""}`}
                        >
                          <CarouselContent className="carousel-content -ml-4 py-7 sm:py-9">
                            {sessionCards.map((card, idx) => (
                              <CarouselItem
                                key={card.id || idx}
                                className={`pl-4 basis-full ${isPhoneInteraction && idx === currentIndex ? "phone-swipe-active-slide" : ""}`}
                              >
                                <div className="flex h-full justify-center px-1 sm:px-3">
                                  <Flashcard
                                    ref={(el) =>
                                      (flashcardRefs.current[idx] = el)
                                    }
                                    card={card}
                                    onSwipe={
                                      getAccessToken() &&
                                      idx === currentIndex &&
                                      currentCard?.id
                                        ? handleProgress
                                        : undefined
                                    }
                                    onNavigate={
                                      idx === currentIndex
                                        ? handlePhoneCardNavigation
                                        : undefined
                                    }
                                    phoneSwipeEnabled={isPhoneInteraction}
                                  />
                                </div>
                              </CarouselItem>
                            ))}
                          </CarouselContent>
                          <div
                            className="mt-1 flex items-center justify-center gap-4"
                            aria-label="Điều hướng thẻ"
                          >
                            <CarouselPrevious className="nav-btn study-nav-btn static flex translate-y-0" />
                            <CarouselNext className="nav-btn study-nav-btn static flex translate-y-0" />
                          </div>
                        </Carousel>
                        {getAccessToken() && currentCard?.id ? (
                          <div className="mx-auto w-full max-w-[740px]">
                            <div
                              className="mt-1 flex justify-center"
                              aria-live="polite"
                            >
                              {progressByCard[currentCard.id] ? (
                                <span
                                  className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-sm font-bold ${progressByCard[currentCard.id] === "known" ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"}`}
                                >
                                  {progressByCard[currentCard.id] ===
                                  "known" ? (
                                    <FaCheck aria-hidden="true" />
                                  ) : (
                                    <FaTimes aria-hidden="true" />
                                  )}
                                  Đã đánh dấu:{" "}
                                  {progressByCard[currentCard.id] === "known"
                                    ? "Thuộc"
                                    : "Chưa thuộc"}
                                </span>
                              ) : (
                                <span className="rounded-full bg-slate-100 px-3 py-1.5 text-sm font-medium text-slate-600">
                                  Chưa đánh giá
                                </span>
                              )}
                            </div>
                            <div className="study-rating-controls mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                              {[
                                [
                                  "unknown",
                                  "Chưa thuộc",
                                  "bg-rose-500 hover:bg-rose-600 focus:ring-rose-200",
                                  "1",
                                ],
                                [
                                  "known",
                                  "Thuộc",
                                  "bg-emerald-600 hover:bg-emerald-700 focus:ring-emerald-200",
                                  "2",
                                ],
                              ].map(
                                ([selectedStatus, label, color, shortcut]) => (
                                  <button
                                    key={selectedStatus}
                                    type="button"
                                    aria-label={`Đánh dấu thẻ ${label.toLowerCase()}`}
                                    aria-pressed={
                                      progressByCard[currentCard.id] ===
                                      selectedStatus
                                    }
                                    disabled={isSavingProgress}
                                    onClick={() =>
                                      handleProgress(selectedStatus)
                                    }
                                    className={`${color} ${progressByCard[currentCard.id] === selectedStatus ? "ring-4 ring-offset-2" : ""} flex min-h-14 items-center justify-center gap-3 rounded-xl px-5 py-3 font-extrabold text-white shadow-sm transition focus:outline-none focus:ring-4 disabled:cursor-not-allowed disabled:opacity-50`}
                                  >
                                    {selectedStatus === "known" ? (
                                      <FaCheck aria-hidden="true" />
                                    ) : (
                                      <FaTimes aria-hidden="true" />
                                    )}
                                    <span>
                                      {isSavingProgress ? "Đang lưu..." : label}
                                    </span>
                                    <kbd
                                      className="rounded border border-white/35 bg-white/15 px-2 py-0.5 text-xs font-bold"
                                      aria-label={`Phím tắt ${shortcut}`}
                                    >
                                      {shortcut}
                                    </kbd>
                                  </button>
                                ),
                              )}
                            </div>
                          </div>
                        ) : (
                          <p className="mt-4 text-center text-sm text-slate-500">
                            Đăng nhập để lưu tiến độ học.
                          </p>
                        )}
                      </div>
                    ) : (
                      <section className="study-empty-panel mt-8 w-full max-w-xl rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center shadow-sm">
                        <h2 className="text-xl font-extrabold text-slate-800">
                          Không có thẻ trong phần học này
                        </h2>
                        <p className="mt-2 text-sm text-slate-500">
                          Hãy chọn lại tất cả thẻ hoặc đánh dấu thêm tiến độ để
                          tạo phiên học.
                        </p>
                        <button
                          type="button"
                          onClick={() => startSession()}
                          className="btn-secondary mt-5"
                        >
                          Học lại tất cả
                        </button>
                      </section>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        )}
        <BulkImportModal
          open={bulkImportOpen}
          onClose={() => setBulkImportOpen(false)}
          onImport={handleBulkImport}
          existingCards={manualCards}
          frontLang={frontLang}
        />
        {showStudyGuide && (
          <div
            className="study-guide-overlay"
            role="presentation"
            onClick={(event) => {
              if (event.target === event.currentTarget) {
                setShowStudyGuide(false);
              }
            }}
          >
            <section
              className="study-guide-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="study-guide-title"
              aria-describedby="study-guide-description"
            >
              <h2 id="study-guide-title">Cách sử dụng thẻ ghi nhớ</h2>
              <p id="study-guide-description">
                Chạm vào thẻ để lật mặt. Cách chuyển thẻ và đánh dấu kết quả
                được thực hiện như sau:
              </p>
              <div className="study-guide-actions">
                <div>
                  <span>VUỐT</span>
                  <p>
                    <strong>Vuốt ngang bình thường</strong>
                    <small>
                      Không cần nhấn giữ — vuốt sang trái hoặc phải để chuyển
                      thẻ.
                    </small>
                  </p>
                </div>
                <div className="is-unknown">
                  <span>GIỮ</span>
                  <p>
                    <strong>Nhấn giữ, rồi vuốt lên trái</strong>
                    <small>Đánh dấu thẻ là CHƯA THUỘC.</small>
                  </p>
                </div>
                <div className="is-known">
                  <span>GIỮ</span>
                  <p>
                    <strong>Nhấn giữ, rồi vuốt lên phải</strong>
                    <small>Đánh dấu thẻ là THUỘC.</small>
                  </p>
                </div>
              </div>
              <button
                type="button"
                className="study-guide-start"
                autoFocus
                onClick={() => setShowStudyGuide(false)}
              >
                Bắt đầu học
              </button>
            </section>
          </div>
        )}
      </div>
      <style>{`
        .tab-btn { flex:1; padding:1rem; font-weight:bold; display:flex; align-items:center; justify-content:center; gap:.5rem; transition:all; color:#6b7280; }
        .tab-btn:hover { background-color:#f9fafb; }
        .tab-btn.active { background-color:#eff6ff; color:#2563eb; border-bottom:2px solid #2563eb; }
        .input-field { width:100%; padding:.75rem; background-color:#f9fafb; border:1px solid #e5e7eb; border-radius:.75rem; outline:none; transition:all; }
        .input-field:focus { box-shadow: 0 0 0 2px #3b82f6; background-color:white; }
        .label-bold { display:block; font-size:0.875rem; font-weight:bold; color:#374151; margin-bottom:0.5rem; }
        .upload-box { border:2px dashed #bfdbfe; border-radius:1rem; display:flex; flex-direction:column; align-items:center; justify-content:center; background-color:#eff6ff; position:relative; cursor:pointer; min-height: 150px; }
        .upload-box:hover { background-color:#dbeafe; border-color:#3b82f6; }
        .btn-primary { padding:1rem; border-radius:0.75rem; background-color:#2563eb; color:white; font-weight:bold; font-size:1.125rem; box-shadow:0 10px 15px -3px rgba(37,99,235,0.3); display:flex; align-items:center; justify-content:center; gap:0.5rem; transition:all; }
        .btn-primary:hover:not(:disabled) { background-color:#1d4ed8; transform:translateY(-1px); }
        .btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
        .btn-success { background-color:#16a34a; color:white; padding:0.5rem 1.5rem; border-radius:0.5rem; font-weight:bold; display:flex; align-items:center; gap:0.5rem; box-shadow:0 4px 6px -1px rgba(22,163,74,0.3); transition:all; }
        .btn-success:hover { background-color:#15803d; }
        .btn-secondary { background-color:white; color:#374151; padding:0.5rem 1rem; border-radius:0.5rem; font-weight:bold; border:1px solid #e5e7eb; box-shadow:0 1px 2px 0 rgba(0,0,0,0.05); transition:all; }
        .btn-secondary:hover { border-color:#3b82f6; color:#2563eb; }
        .btn-dashed { border:2px dashed #d1d5db; color:#6b7280; font-weight:bold; border-radius:0.75rem; display:flex; align-items:center; justify-content:center; gap:0.5rem; transition:all; }
        .btn-dashed:hover { border-color:#3b82f6; color:#2563eb; background-color:#eff6ff; }
        .nav-btn { height:3rem; width:3rem; background-color:white; border-radius:9999px; border:1px solid #e5e7eb; box-shadow:0 4px 6px -1px rgba(0,0,0,0.1); color:#2563eb; transition:all; display:flex; align-items:center; justify-content:center; }
        .nav-btn:hover { background-color:#2563eb; color:white; transform:scale(1.1); }
        @media (max-width: 639px) {
          .create-deck-page .create-deck-content { max-width:30rem; padding: .75rem 1rem calc(5.75rem + env(safe-area-inset-bottom)); }
          .create-deck-page .create-deck-appbar { min-height:44px; margin-bottom:.75rem; }
          .create-deck-page .create-deck-appbar button { min-height:44px; padding:.35rem 0; }
          .create-deck-page .create-deck-card { border-radius:1.25rem; box-shadow:0 8px 22px rgba(15,23,42,.08); }
          .create-deck-page .tab-btn { min-height:48px; padding:.65rem .5rem; font-size:.92rem; }
          .create-deck-page .create-deck-form { padding:.875rem; }
          .create-deck-page .create-deck-form > .mb-6 { margin-bottom:1rem; }
          .create-deck-page .label-bold { margin-bottom:.35rem; }
          .create-deck-page .input-field { min-height:46px; padding:.65rem .75rem; font-size:16px; }
          .create-deck-page .ai-provider-panel { margin-bottom:1rem; padding:.7rem; }
          .create-deck-page .ai-provider-panel > p { margin-bottom:.6rem; font-size:.72rem; }
          .create-deck-page .ai-provider-option { min-height:76px; padding:.7rem .85rem; }
          .create-deck-page .ai-provider-option span:last-child { margin-top:.2rem; font-size:.78rem; line-height:1.25rem; }
          .create-deck-page .deck-language-panel { margin-bottom:1rem; gap:.75rem; }
          .create-deck-page .deck-language-panel > div > div { border-radius:.85rem; padding:.75rem; }
          .create-deck-page .deck-language-panel select { min-height:44px; font-size:16px; }
          .create-deck-page .deck-language-panel label { margin-bottom:.35rem; }
          .create-deck-page .upload-section { margin-bottom:1rem; padding:.75rem; }
          .create-deck-page .upload-box { min-height:104px; padding:1rem; }
          .create-deck-page .upload-box > svg { font-size:2.1rem; margin-bottom:.35rem; }
          .create-deck-page .upload-box p { font-size:.8rem; text-align:center; }
          .create-deck-page .btn-primary { min-height:50px; margin-top:1rem; padding:.75rem; font-size:1rem; }
        }
      `}</style>
    </div>
  );
}
