import { useEffect, useState } from "react";
import { mobileDialogEventName } from "../lib/mobileDialogs";

export default function MobileDialogHost() {
  const [dialog, setDialog] = useState(null);

  useEffect(() => {
    const open = (event) => setDialog(event.detail);
    window.addEventListener(mobileDialogEventName, open);
    return () => window.removeEventListener(mobileDialogEventName, open);
  }, []);

  if (!dialog) return null;

  const close = (confirmed) => {
    dialog.resolve?.(confirmed);
    setDialog(null);
  };

  return (
    <div className="mobile-dialog-overlay" role="presentation">
      <section className="mobile-dialog" role="dialog" aria-modal="true" aria-labelledby="mobile-dialog-message">
        <span className="mobile-dialog-icon" aria-hidden="true">?</span>
        <p id="mobile-dialog-message">{dialog.message}</p>
        <div className={`mobile-dialog-actions ${dialog.kind === "alert" ? "is-alert" : ""}`}>
          {dialog.kind === "confirm" && <button type="button" onClick={() => close(false)} className="mobile-dialog-cancel">Hủy</button>}
          <button type="button" autoFocus onClick={() => close(true)} className="mobile-dialog-confirm">{dialog.kind === "confirm" ? "Xác nhận" : "Đã hiểu"}</button>
        </div>
      </section>
    </div>
  );
}
