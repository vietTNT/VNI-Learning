import React, { useEffect, useState } from "react";
import api from "../lib/api";

const DEFAULT_COVER = "/assets/book_n2_vocabulary_cutout.png";
const DEFAULT_COVER_WEBP = "/assets/book_n2_vocabulary_cutout-864.webp";
const DEFAULT_COVER_SOURCE = {
  fallback: DEFAULT_COVER,
  webp: "/assets/book_n2_vocabulary_cutout-480.webp 480w, /assets/book_n2_vocabulary_cutout-864.webp 864w",
  sizes: "(max-width: 767px) 38vw, 480px",
  width: 1086,
  height: 1448,
};
const SYSTEM_COVER_SOURCES = {
  [DEFAULT_COVER]: DEFAULT_COVER_SOURCE,
  [DEFAULT_COVER_WEBP]: DEFAULT_COVER_SOURCE,
  "/assets/japanese_header_sakura_fuji_overlay.webp": {
    fallback: "/assets/japanese_header_sakura_fuji_overlay.png",
    webp: "/assets/japanese_header_sakura_fuji_overlay.webp",
    width: 772,
    height: 380,
  },
  "/assets/japanese_milk_pink_washi_background.webp": {
    fallback: "/assets/japanese_milk_pink_washi_background.png",
    webp: "/assets/japanese_milk_pink_washi_background.webp",
    width: 1080,
    height: 1920,
  },
};

export default function BookCover({
  compact = false,
  src = DEFAULT_COVER,
  requiresAuth = false,
  alt = "Bìa Sách Từ Vựng N2",
  priority = false,
}) {
  const [privateCover, setPrivateCover] = useState({ source: "", url: "" });

  useEffect(() => {
    if (!requiresAuth || !src) return undefined;
    let active = true;
    let objectUrl = "";
    api.get(src, { responseType: "blob" })
      .then((response) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(response.data);
        setPrivateCover({ source: src, url: objectUrl });
      })
      .catch(() => { if (active) setPrivateCover({ source: src, url: DEFAULT_COVER }); });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [requiresAuth, src]);

  const resolvedSrc = requiresAuth
    ? (privateCover.source === src ? privateCover.url : "")
    : src;
  const imageSrc = resolvedSrc || DEFAULT_COVER;
  const optimized = !requiresAuth ? SYSTEM_COVER_SOURCES[imageSrc] : null;
  const dimensions = optimized || { width: 1086, height: 1448 };
  const image = (
    <img
      src={optimized?.fallback || imageSrc}
      alt={alt}
      width={dimensions.width}
      height={dimensions.height}
      loading={priority ? "eager" : "lazy"}
      decoding="async"
      fetchPriority={priority ? "high" : "auto"}
    />
  );

  return (
    <div className={`book-cover ${compact ? "book-cover-compact" : ""}`}>
      {optimized ? (
        <picture>
          <source type="image/webp" srcSet={optimized.webp} sizes={optimized.sizes} />
          {image}
        </picture>
      ) : image}
    </div>
  );
}
