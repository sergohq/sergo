import { useEffect, useState } from "react";

const DETAILS_KEY = "sergo.detailsOpen";
/**
 * Below this width the details pane starts closed: the list would have no room for the name
 * column.
 */
const NARROW_DETAILS = "(max-width: 999px)";

/**
  * Whether the details pane is open. The screens with a list and a details pane (Drive, API keys)
  * share this value. The choice made in a wide window (saved) and the one made in a narrow window
  * (not saved) are kept apart, as in the Sidebar. The pane closes when the window becomes narrow
  * and stays open if opened after that. When the window is wide again, the saved choice returns.
 */
export function useDetailsOpen(): [boolean, (v: boolean) => void] {
  const [userDetails, setUserDetails] = useState(() => {
    try { return localStorage.getItem(DETAILS_KEY) !== "0"; } catch { return true; }
  });
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_DETAILS).matches);
  const [narrowOpen, setNarrowOpen] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(NARROW_DETAILS);
    const on = () => { setNarrow(mq.matches); setNarrowOpen(false); };
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  useEffect(() => {
    try { localStorage.setItem(DETAILS_KEY, userDetails ? "1" : "0"); } catch { /* not saved */ }
  }, [userDetails]);
  return [narrow ? narrowOpen : userDetails, (v) => (narrow ? setNarrowOpen(v) : setUserDetails(v))];
}
