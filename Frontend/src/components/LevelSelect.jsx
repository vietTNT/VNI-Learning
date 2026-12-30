import React, { useState, useRef, useEffect } from "react";
import { FaCheck, FaChevronDown, FaGraduationCap } from "react-icons/fa";

const JAPANESE_LEVEL_OPTIONS = [
  { value: "alphabet", label: "", code: "Bảng chữ cái", subtext: "", color: "amber" },
  { value: "n5", label: "", code: "N5", subtext: "", color: "emerald" },
  { value: "n4", label: "", code: "N4", subtext: "", color: "teal" },
  { value: "n3", label: "", code: "N3", subtext: "", color: "sky" },
  { value: "n2", label: "", code: "N2", subtext: "", color: "indigo" },
  { value: "n1", label: "", code: "N1", subtext: "", color: "rose" },
];

/**
 * LevelSelect - Component chọn Trình độ JLPT dạng Custom Dropdown Select hiện đại.
 * Thiết kế gọn gàng, hiệu ứng mượt mà, tối ưu đa phương tiện (từ Samsung S8 ~360px đến PC).
 */
export default function LevelSelect({
  value = "n5",
  onChange,
  ariaLabel = "Trình độ JLPT",
  id = "jlpt-level-select",
  className = "",
  showTitle = true,
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef(null);

  const selectedOption =
    JAPANESE_LEVEL_OPTIONS.find((opt) => opt.value === value) || JAPANESE_LEVEL_OPTIONS[1];

  // Auto-close on click outside or Escape key
  useEffect(() => {
    const handleOutsideClick = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === "Escape") setOpen(false);
    };

    document.addEventListener("mousedown", handleOutsideClick);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleOutsideClick);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  const handleSelect = (val) => {
    if (onChange) onChange(val);
    setOpen(false);
  };

  return (
    <div ref={containerRef} className={`jlpt-level-select-container ${className}`}>
      {/* Header & Title */}
      {showTitle && (
        <div className="mb-2">
          <span className="flex items-center gap-1.5 text-xs sm:text-sm font-bold text-slate-800 dark:text-slate-100">
            <FaGraduationCap aria-hidden="true" className="text-indigo-600 dark:text-indigo-400 text-sm" />
            Trình độ JLPT
          </span>

        </div>
      )}

      <div className="relative w-full">
        {/* Hidden native select synced for RTL automated tests and screen reader form compatibility */}
        <select
          id={id}
          aria-label={ariaLabel}
          value={value}
          onChange={(e) => handleSelect(e.target.value)}
          className="sr-only"
          tabIndex={-1}
        >
          {JAPANESE_LEVEL_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label} ({opt.subtext})
            </option>
          ))}
        </select>

        {/* Custom Animated Select Trigger Button */}
        <button
          type="button"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-label={ariaLabel}
          onClick={() => setOpen((prev) => !prev)}
          className={`flex min-h-[42px] w-full items-center justify-between gap-2.5 rounded-xl border bg-white px-3 py-2 text-xs sm:text-sm font-semibold shadow-sm transition-all duration-200 cursor-pointer active:scale-[0.99] dark:bg-slate-800 ${
            open
              ? "border-indigo-500 ring-4 ring-indigo-500/15 text-indigo-900 dark:text-indigo-200 dark:border-indigo-500"
              : "border-slate-200/90 text-slate-800 hover:border-indigo-300 dark:border-slate-700 dark:text-slate-100 dark:hover:border-slate-600"
          }`}
        >
          <span className="flex items-center gap-2 truncate">
            <span className={`jlpt-level-badge jlpt-level-badge-${selectedOption.color} px-2 py-0.5 text-[11px] font-bold rounded-md flex-shrink-0`}>
              {selectedOption.code}
            </span>
            <span className="truncate text-slate-800 dark:text-slate-100 font-bold">{selectedOption.label}</span>
            <span className="text-[11px] font-normal text-slate-400 dark:text-slate-400 truncate">({selectedOption.subtext})</span>
          </span>
          <FaChevronDown
            className={`text-slate-400 transition-transform duration-200 text-xs flex-shrink-0 ${
              open ? "rotate-180 text-indigo-600 dark:text-indigo-400" : ""
            }`}
            aria-hidden="true"
          />
        </button>

        {/* Animated Custom Dropdown Popover List */}
        {open && (
          <div
            className="jlpt-level-dropdown-menu absolute left-0 right-0 top-[calc(100%+6px)] z-50 max-h-56 overflow-y-auto rounded-xl border border-slate-200/90 bg-white/95 p-1.5 shadow-xl shadow-slate-900/10 backdrop-blur-md transition-all duration-150 animate-in fade-in slide-in-from-top-2 dark:border-slate-700 dark:bg-slate-800/95"
            role="listbox"
          >
            {JAPANESE_LEVEL_OPTIONS.map((opt) => {
              const isSelected = opt.value === value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => handleSelect(opt.value)}
                  className={`flex min-h-[38px] w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-xs sm:text-sm font-medium transition cursor-pointer ${
                    isSelected
                      ? "bg-indigo-50/90 text-indigo-700 font-bold dark:bg-indigo-950/70 dark:text-indigo-300"
                      : "text-slate-700 hover:bg-slate-50 hover:text-indigo-600 dark:text-slate-200 dark:hover:bg-slate-700/60 dark:hover:text-indigo-400"
                  }`}
                >
                  <span className="flex items-center gap-2 truncate">
                    <span className={`jlpt-level-badge jlpt-level-badge-${opt.color} px-1.5 py-0.5 text-[10px] font-bold rounded`}>
                      {opt.code}
                    </span>
                    <span>{opt.label}</span>
                  </span>
                  <span className="flex items-center gap-2 flex-shrink-0">
                    <span className="text-[11px] font-normal text-slate-400">{opt.subtext}</span>
                    {isSelected && <FaCheck className="text-indigo-600 dark:text-indigo-400 text-xs" aria-hidden="true" />}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
