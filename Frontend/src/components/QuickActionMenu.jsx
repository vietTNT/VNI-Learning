import { useEffect, useId, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import "./QuickActionMenu.css";

const QUICK_ACTION_OPEN_EVENT = "vni:quick-action-menu-open";

function PlusIcon() {
  return (
    <svg viewBox="0 0 40 40" aria-hidden="true">
      <path d="M20 9v22M9 20h22" fill="none" stroke="currentColor" strokeLinecap="round" strokeWidth="4" />
    </svg>
  );
}

const LIBRARY_ACTIONS = [
  {
    id: "create-book",
    label: "Tạo sách",
    iconSrc: "/assets/quick-action-create-book.png",
    className: "quick-action-create",
    destination: "/books/create",
  },
  {
    id: "books",
    label: "Sách",
    iconSrc: "/assets/quick-action-books.png",
    className: "quick-action-books",
    destination: "/?view=books",
    view: "books",
  },
  {
    id: "flashcards",
    label: "Flashcard",
    iconSrc: "/assets/quick-action-flashcards.png",
    className: "quick-action-flashcards",
    destination: "/?view=flashcards",
    view: "flashcards",
  },
];

const COMMUNITY_ACTIONS = LIBRARY_ACTIONS.filter(({ id }) => id !== "create-book").map((action) => ({
  ...action,
  destination: action.view === "books"
    ? "/community?view=books"
    : "/community?view=flashcards",
}));

const ACTION_CONFIG = {
  library: {
    pathname: "/",
    actions: LIBRARY_ACTIONS,
    menuLabel: "Thao tác nhanh trong thư viện",
  },
  community: {
    pathname: "/community",
    actions: COMMUNITY_ACTIONS,
    menuLabel: "Thao tác nhanh trong cộng đồng",
  },
};

/** Floating collection actions, kept outside the scrolling page. */
export default function QuickActionMenu({ visible = true, mode = "library" }) {
  const [open, setOpen] = useState(false);
  const menuRef = useRef(null);
  const triggerRef = useRef(null);
  const itemRefs = useRef([]);
  const focusAfterOpenRef = useRef(0);
  const menuId = useId();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const config = ACTION_CONFIG[mode] || ACTION_CONFIG.library;
  const actions = config.actions;
  const isVisible = visible && pathname === config.pathname;
  const activeView = new URLSearchParams(search).get("view");
  const libraryView = activeView === "books" || activeView === "flashcards"
    ? activeView
    : "all";

  useEffect(() => {
    const closeWhenAnotherMenuOpens = (event) => {
      if (event.detail !== menuRef.current) setOpen(false);
    };
    document.addEventListener(QUICK_ACTION_OPEN_EVENT, closeWhenAnotherMenuOpens);
    return () => {
      document.removeEventListener(QUICK_ACTION_OPEN_EVENT, closeWhenAnotherMenuOpens);
    };
  }, []);

  useEffect(() => {
    if (open) itemRefs.current[focusAfterOpenRef.current]?.focus();
  }, [open]);

  useEffect(() => {
    if (!isVisible || !open) return undefined;
    const closeOnOutsidePointer = (event) => {
      if (!menuRef.current?.contains(event.target)) setOpen(false);
    };
    const closeOnEscape = (event) => {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [isVisible, open]);

  if (!isVisible) return null;

  const openMenu = (focusIndex = 0) => {
    focusAfterOpenRef.current = focusIndex;
    document.dispatchEvent(
      new CustomEvent(QUICK_ACTION_OPEN_EVENT, { detail: menuRef.current }),
    );
    setOpen(true);
  };

  const runAction = (destination) => {
    setOpen(false);
    navigate(destination);
    triggerRef.current?.focus();
  };

  const handleMenuKeyDown = (event) => {
    const currentIndex = itemRefs.current.indexOf(document.activeElement);
    let nextIndex;

    if (event.key === "ArrowDown") {
      nextIndex = (currentIndex + 1) % actions.length;
    } else if (event.key === "ArrowUp") {
      nextIndex = (currentIndex - 1 + actions.length) % actions.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = actions.length - 1;
    } else {
      return;
    }

    event.preventDefault();
    itemRefs.current[nextIndex]?.focus();
  };

  return (
    <div
      ref={menuRef}
      className={`quick-action-menu ${open ? "is-open" : ""}`}
      data-library-view={libraryView}
      data-action-surface={mode}
    >
      <svg
        className="quick-action-lines"
        viewBox="0 0 304 320"
        aria-hidden="true"
        focusable="false"
      >
        {mode === "community" ? (
          <>
            <path d="M263 279 C254 220 230 172 191 145" />
            <path d="M263 279 C230 242 194 225 153 224" />
          </>
        ) : (
          <>
            <path d="M263 279 C297 218 300 132 270 78" />
            <path d="M263 279 C254 220 230 172 191 145" />
            <path d="M263 279 C230 242 194 225 153 224" />
            <circle cx="270" cy="78" r="4.5" />
            <circle cx="191" cy="145" r="4.5" />
            <circle cx="153" cy="224" r="4.5" />
          </>
        )}
      </svg>
      <div
        id={menuId}
        className="quick-action-items"
        role="menu"
        aria-label={config.menuLabel}
        aria-hidden={!open}
        onKeyDown={handleMenuKeyDown}
      >
        {actions.map(({ id, label, iconSrc, className, destination, view }, index) => (
          <button
            key={id}
            ref={(node) => { itemRefs.current[index] = node; }}
            type="button"
            role={view ? "menuitemradio" : "menuitem"}
            aria-label={label}
            aria-checked={view ? activeView === view : undefined}
            className={`quick-action-item ${className}`}
            tabIndex={open ? 0 : -1}
            onClick={() => runAction(destination)}
          >
            <span className="quick-action-label">{label}</span>
            <span className="quick-action-icon" aria-hidden="true">
              <img
                src={iconSrc}
                alt=""
                width="112"
                height="112"
                decoding="async"
                draggable="false"
              />
            </span>
          </button>
        ))}
      </div>
      <button
        ref={triggerRef}
        type="button"
        className="quick-action-trigger"
        aria-label={open ? "Đóng thao tác nhanh" : "Mở thao tác nhanh"}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={menuId}
        onClick={() => {
          if (open) setOpen(false);
          else openMenu();
        }}
        onKeyDown={(event) => {
          if (!open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
            event.preventDefault();
            openMenu(event.key === "ArrowUp" ? actions.length - 1 : 0);
          }
        }}
      >
        <PlusIcon />
      </button>
    </div>
  );
}
