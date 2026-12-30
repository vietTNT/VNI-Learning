import { useEffect, useState } from "react";

const PHONE_INTERACTION_QUERY = "(max-width: 599px) and (pointer: coarse)";

export default function useIsPhoneInteraction() {
  const getMatch = () =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(PHONE_INTERACTION_QUERY).matches;

  const [isPhoneInteraction, setIsPhoneInteraction] = useState(getMatch);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const query = window.matchMedia(PHONE_INTERACTION_QUERY);
    const update = () => setIsPhoneInteraction(query.matches);

    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);

  return isPhoneInteraction;
}
