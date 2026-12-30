import React, { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import api from "../lib/api";
import CreateDeck from "./CreateDeck";

export default function CommunityDeckScreen() {
  const { deckId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [deck, setDeck] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    api.get(`decks/${deckId}/`)
      .then((response) => {
        if (active) setDeck(response.data);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [deckId]);

  if (error) {
    return (
      <main className="book-detail-page">
        <p className="book-state" role="alert">
          Không thể tải bộ flashcard công khai.
        </p>
        <div className="book-load-more">
          <button
            type="button"
            className="book-open-button"
            onClick={() => navigate("/community", { replace: true })}
          >
            Quay lại cộng đồng
          </button>
        </div>
      </main>
    );
  }

  if (!deck) {
    return (
      <main className="book-detail-page">
        <p className="book-state" role="status">Đang tải flashcard…</p>
      </main>
    );
  }

  return (
    <CreateDeck
      initialDeck={deck}
      readOnly
      returnTo={location.state?.returnTo || "/community"}
    />
  );
}
