const PHONE_QUERY = "(max-width: 599px) and (pointer: coarse)";
const EVENT_NAME = "mobile-dialog:open";

function isPhoneInteraction() {
  return typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(PHONE_QUERY).matches;
}

export function mobileConfirm(message) {
  if (!isPhoneInteraction()) return Promise.resolve(window.confirm(message));

  return new Promise((resolve) => {
    window.dispatchEvent(new CustomEvent(EVENT_NAME, {
      detail: { kind: "confirm", message, resolve },
    }));
  });
}

export function mobileAlert(message) {
  if (!isPhoneInteraction()) {
    window.alert(message);
    return;
  }
  window.dispatchEvent(new CustomEvent(EVENT_NAME, {
    detail: { kind: "alert", message },
  }));
}

export { EVENT_NAME as mobileDialogEventName };
