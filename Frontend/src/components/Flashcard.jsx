import React, { useEffect, useRef, useState, useImperativeHandle, forwardRef } from "react";
import { FaEye, FaEyeSlash } from "react-icons/fa";
import "./Flashcard.css";

const HOLD_DELAY_MS = 280;
const NAVIGATE_THRESHOLD_PX = 52;

const Flashcard = forwardRef(({ card, onSwipe, onNavigate, phoneSwipeEnabled = false }, ref) => {
  const [isFlipped, setIsFlipped] = useState(false);
  const [showReading, setShowReading] = useState(false);
  const pointerStart = useRef(null);
  const dragOffset = useRef({ x: 0, y: 0 });
  const cardElement = useRef(null);
  const animationFrame = useRef(null);
  const exitAnimation = useRef(null);
  const holdTimer = useRef(null);
  const isHeld = useRef(false);
  const gestureMode = useRef("idle");
  const swipeLocked = useRef(false);
  const didDrag = useRef(false);

  const supportsPhoneGesture = () => Boolean(phoneSwipeEnabled && (onSwipe || onNavigate));
  const paintDrag = ({ x, y }) => {
    const element = cardElement.current;
    if (!element) return;
    element.style.transition = "none";
    const lift = -12 + Math.min(0, y) * 0.68;
    element.style.transform = `translate3d(${x * 0.78}px, ${lift}px, 0) rotate(${x / 30}deg) scale(1.012)`;
    const upwardProgress = Math.min(1, Math.max(0, -y) / 105);
    const knownOpacity = String(Math.min(1, (Math.max(0, x) / 95) * upwardProgress));
    const unknownOpacity = String(Math.min(1, (Math.max(0, -x) / 95) * upwardProgress));
    element.style.setProperty("--swipe-known-opacity", knownOpacity);
    element.style.setProperty("--swipe-unknown-opacity", unknownOpacity);
    element.parentElement?.style.setProperty("--swipe-known-opacity", knownOpacity);
    element.parentElement?.style.setProperty("--swipe-unknown-opacity", unknownOpacity);
  };
  const paintNavigationDrag = (x) => {
    const element = cardElement.current;
    if (!element) return;
    const resistedX = Math.max(-135, Math.min(135, x * 0.72));
    element.style.transition = "none";
    element.style.transform = `translate3d(${resistedX}px, 0, 0) rotate(${resistedX / 55}deg)`;
  };
  const resetDrag = ({ immediate = false } = {}) => {
    dragOffset.current = { x: 0, y: 0 };
    pointerStart.current = null;
    isHeld.current = false;
    gestureMode.current = "idle";
    if (animationFrame.current) {
      window.cancelAnimationFrame(animationFrame.current);
      animationFrame.current = null;
    }
    const element = cardElement.current;
    if (!element) return;
    element.style.transition = immediate
      ? "none"
      : "transform 210ms cubic-bezier(.18,.82,.24,1), opacity 150ms ease";
    element.style.transform = "translate3d(0, 0, 0) rotate(0deg) scale(1)";
    element.style.opacity = "1";
    element.style.setProperty("--swipe-known-opacity", "0");
    element.style.setProperty("--swipe-unknown-opacity", "0");
    element.parentElement?.style.setProperty("--swipe-known-opacity", "0");
    element.parentElement?.style.setProperty("--swipe-unknown-opacity", "0");
  };
  useEffect(() => () => {
    if (animationFrame.current) window.cancelAnimationFrame(animationFrame.current);
    if (holdTimer.current) window.clearTimeout(holdTimer.current);
    exitAnimation.current?.cancel();
  }, []);
  const handlePointerDown = (event) => {
    if (!supportsPhoneGesture() || swipeLocked.current) return;
    pointerStart.current = { x: event.clientX, y: event.clientY };
    didDrag.current = false;
    isHeld.current = false;
    gestureMode.current = "pending";
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (onSwipe) {
      holdTimer.current = window.setTimeout(() => {
        isHeld.current = true;
        didDrag.current = true;
        gestureMode.current = "mark";
        paintDrag({ x: 0, y: 0 });
      }, HOLD_DELAY_MS);
    }
  };
  const handlePointerMove = (event) => {
    if (pointerStart.current === null) return;
    const rawX = event.clientX - pointerStart.current.x;
    const rawY = event.clientY - pointerStart.current.y;
    if (gestureMode.current === "pending") {
      if (Math.abs(rawX) <= 10 && Math.abs(rawY) <= 10) return;
      window.clearTimeout(holdTimer.current);
      didDrag.current = true;
      if (Math.abs(rawX) > Math.abs(rawY) * 1.1 && onNavigate) {
        gestureMode.current = "navigate";
      } else {
        pointerStart.current = null;
        gestureMode.current = "idle";
      }
    }
    if (gestureMode.current === "navigate") {
      event.preventDefault();
      dragOffset.current = { x: rawX, y: 0 };
      paintNavigationDrag(rawX);
      return;
    }
    if (!isHeld.current) return;
    event.preventDefault();
    event.stopPropagation();
    const nextOffset = {
      x: Math.max(-180, Math.min(180, rawX)),
      y: Math.max(-210, Math.min(50, rawY)),
    };
    dragOffset.current = nextOffset;
    if (Math.abs(nextOffset.x) > 8 || Math.abs(nextOffset.y) > 8) didDrag.current = true;
    if (animationFrame.current) return;
    animationFrame.current = window.requestAnimationFrame(() => {
      animationFrame.current = null;
      paintDrag(dragOffset.current);
    });
  };
  const finishSwipe = (event) => {
    if (pointerStart.current === null) return;
    event?.stopPropagation();
    window.clearTimeout(holdTimer.current);
    if (gestureMode.current === "navigate") {
      const offsetX = dragOffset.current.x;
      const direction = offsetX < 0 ? "next" : "previous";
      resetDrag({ immediate: Math.abs(offsetX) >= NAVIGATE_THRESHOLD_PX });
      if (Math.abs(offsetX) >= NAVIGATE_THRESHOLD_PX) onNavigate?.(direction);
      return;
    }
    if (!isHeld.current) {
      pointerStart.current = null;
      gestureMode.current = "idle";
      return;
    }
    const offset = dragOffset.current;
    pointerStart.current = null;
    if (offset.y > -82 || Math.abs(offset.x) < 38) {
      resetDrag();
      return;
    }
    const status = offset.x > 0 ? "known" : "unknown";
    swipeLocked.current = true;
    const direction = offset.x > 0 ? 1 : -1;
    const width = window.innerWidth || 400;
    const height = window.innerHeight || 700;
    const element = cardElement.current;
    exitAnimation.current = element?.animate([
      { transform: element.style.transform, opacity: 1 },
      { transform: `translate3d(${direction * width * .44}px, -${height * .3}px, 0) rotate(${direction * 14}deg) scale(1.012)`, opacity: 1, offset: .48 },
      { transform: `translate3d(${direction * width * 1.16}px, -${height * .74}px, 0) rotate(${direction * 25}deg) scale(.98)`, opacity: 0 },
    ], { duration: 300, easing: "cubic-bezier(.18,.8,.22,1)", fill: "forwards" });
    Promise.resolve(exitAnimation.current?.finished).catch(() => undefined).then(() => {
      Promise.resolve(onSwipe(status)).finally(() => {
        swipeLocked.current = false;
        exitAnimation.current?.cancel();
        exitAnimation.current = null;
        resetDrag({ immediate: true });
      });
    });
  };
  const cancelGesture = () => {
    window.clearTimeout(holdTimer.current);
    if (pointerStart.current !== null) didDrag.current = true;
    resetDrag();
  };

  // Hàm này giúp component cha (CreateDeck) điều khiển được thẻ con
  useImperativeHandle(ref, () => ({
    toggleFlip: () => {
      setIsFlipped((prev) => !prev);
    },
    resetFlip: () => {
      setIsFlipped(false);
      setShowReading(false);
    },
  }));

  return (
    <div className={`flashcard-swipe-stage study-flashcard w-full mx-auto animate-slide-in ${phoneSwipeEnabled ? "phone-swipe-stage" : ""}`}>
      {phoneSwipeEnabled && (
        <div className="flashcard-swipe-zones" aria-hidden="true">
          <div className="flashcard-swipe-zone flashcard-swipe-zone-unknown">
            <strong>Chưa thuộc</strong>
          </div>
          <div className="flashcard-swipe-zone flashcard-swipe-zone-known">
            <strong>Thuộc</strong>
          </div>
        </div>
      )}
      <div
        ref={cardElement}
        className={`flashcard-container relative z-10 h-full w-full cursor-pointer group perspective-1000 ${phoneSwipeEnabled ? "phone-swipe-card" : ""}`}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={finishSwipe}
        onPointerCancel={cancelGesture}
        onContextMenu={(event) => {
          if (phoneSwipeEnabled) event.preventDefault();
        }}
        onClick={() => {
          if (didDrag.current || swipeLocked.current) {
            didDrag.current = false;
            return;
          }
          setIsFlipped(!isFlipped);
        }}
      >
      {phoneSwipeEnabled && <><span className="flashcard-swipe-badge flashcard-swipe-known">THUỘC</span><span className="flashcard-swipe-badge flashcard-swipe-unknown">CHƯA THUỘC</span></>}
      <div
        className={`flashcard-inner ${
          isFlipped ? "is-flipped" : ""
        } relative w-full h-full duration-500 transform-style-3d`}
      >
        {/* --- MẶT TRƯỚC (CÂU HỎI) --- */}
        <div className="flashcard-front absolute inset-0 w-full h-full backface-hidden rounded-3xl bg-white border border-gray-100 shadow-[0_8px_30px_rgb(0,0,0,0.04)] flex flex-col items-center justify-center p-8 group-hover:shadow-[0_8px_30px_rgb(59,130,246,0.1)] transition-all">
          <img
            className="flashcard-torii-scene"
            src="/assets/torii-scene.webp"
            alt=""
            aria-hidden="true"
          />
          <div className="flashcard-type-badge absolute top-6 left-6 px-3 py-1 bg-blue-50 text-blue-600 text-xs font-bold uppercase tracking-wider rounded-full">
            Thuật ngữ
          </div>

          <h3 className="flashcard-main-term max-w-full break-words px-3 text-center text-4xl font-extrabold text-gray-800 leading-tight sm:text-5xl lg:text-6xl" lang="ja">
            {card.front_content}
          </h3>

          {card.front_reading && (
            <div className="flashcard-reading-wrap mt-5 text-center">
              {showReading && <p className="flashcard-reading mb-3 text-2xl font-bold text-blue-700" lang="ja">{card.front_reading}</p>}
              <button
                type="button"
                aria-pressed={showReading}
                onClick={(event) => {
                  event.stopPropagation();
                  setShowReading((visible) => !visible);
                }}
                className="flashcard-reading-toggle min-h-11 rounded-xl border border-blue-200 bg-blue-50 px-4 font-bold text-blue-700 hover:bg-blue-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                {showReading ? <FaEyeSlash aria-hidden="true" /> : <FaEye aria-hidden="true" />}
                {showReading ? "Ẩn Hiragana" : "Hiện Hiragana"}
              </button>
            </div>
          )}

          <div className="flashcard-flip-hint absolute bottom-6 text-gray-400 text-sm flex items-center gap-2 animate-pulse">
            <span className="kbd font-sans bg-gray-100 px-2 py-0.5 rounded text-xs border border-gray-200">
              Space
            </span>
            <span>để lật</span>
          </div>
        </div>

        {/* --- MẶT SAU (ĐÁP ÁN) --- */}
        <div className="flashcard-back absolute inset-0 w-full h-full backface-hidden rotate-y-180 rounded-3xl bg-gradient-to-br from-blue-600 to-indigo-700 text-white flex flex-col items-center justify-center p-8 shadow-xl">
          <div className="flashcard-back-label absolute top-6 left-6 px-3 py-1 bg-white/20 text-white text-xs font-bold uppercase tracking-wider rounded-full backdrop-blur-sm">
            Định nghĩa
          </div>

          <h3 className="flashcard-back-meaning text-3xl md:text-4xl font-semibold text-center leading-relaxed sm:text-4xl lg:text-5xl">
            {card.back_content}
          </h3>

          <div className="absolute -bottom-10 -right-10 w-40 h-40 bg-white/10 rounded-full blur-2xl"></div>
          <div className="absolute -top-10 -left-10 w-40 h-40 bg-blue-400/20 rounded-full blur-2xl"></div>
        </div>
      </div>
      </div>
    </div>
  );
});

Flashcard.displayName = "Flashcard";
export default Flashcard;
