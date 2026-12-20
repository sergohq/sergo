import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, session } from "../api/client";
import type { Folder, List } from "../api/types";
import type { LoadState } from "./ScreenState";

interface ShellState {
  folders: Folder[];
  foldersState: LoadState;
  /** Loads the folder list (again). The Sidebar and the Documents screen share one list. */
  refreshFolders: () => Promise<void>;
  /**
   * Loads once per session, keyed by its token. Signing in again as the same user loads again:
   * when a session ends, the request that finds out fails with 401 and leaves the list in error.
   */
  ensureFolders: (token: string) => void;
  /**
   * The Sidebar width (when expanded) and whether it is collapsed. Both persist across screens.
   * In a narrow window it collapses by itself.
   */
  sidebarWidth: number;
  setSidebarWidth: (w: number) => void;
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (v: boolean) => void;
  /**
   * Whether the details pane on the right is showing. If so the Sidebar collapses at a wider
   * window width. Drive reports it.
   */
  setDetailsShown: (v: boolean) => void;
  /**
   * Keeps the Sidebar collapsed while a screen that needs the full width (an open document) is
   * showing. The user's own choice is not changed.
   */
  setSidebarYield: (v: boolean) => void;
}
/** Whose list it is. useShell compares it with the signed-in user. */
type Provided = ShellState & { foldersFor: string | null };

export const SIDEBAR_DEFAULT = 240;
export const SIDEBAR_MIN = 200;
export const SIDEBAR_MAX = 400;
const WIDTH_KEY = "sergo.sidebarWidth";
const COLLAPSED_KEY = "sergo.sidebarCollapsed";
/**
  * Below these widths the Sidebar collapses to a rail. With the details pane: 1100, where the
  * expanded 240 + the list + 280 no longer fit. Without it: 860, where 240 + the list (620, wide
  * enough to show the Uploaded column) no longer fit.
 */
const NARROW_WITH_DETAILS = "(max-width: 1099px)";
const NARROW_ALONE = "(max-width: 859px)";

function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const change = () => setOn(mq.matches);
    mq.addEventListener("change", change);
    return () => mq.removeEventListener("change", change);
  }, [query]);
  return on;
}

// These are one viewer's preferences, so browser storage is enough. Unreadable values fall back
// to the default.
function readStored<T>(key: string, parse: (v: string) => T, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : parse(v);
  } catch {
    return fallback;
  }
}
function writeStored(key: string, v: string) {
  try { localStorage.setItem(key, v); } catch { /* not saved: this screen still works */ }
}

const Ctx = createContext<Provided | null>(null);

/**
  * The Sidebar tree and the Documents screen share the folder list. If each screen loaded its own,
  * the tree would not learn of a newly created folder, so one place holds the list and both read
  * it from here.
 */
export function ShellProvider({ children }: { children: React.ReactNode }) {
  const [folders, setFolders] = useState<Folder[]>([]);
  const [foldersState, setFoldersState] = useState<LoadState>("loading");
  const [foldersFor, setFoldersFor] = useState<string | null>(null);
  const loadedIn = useRef<string | null>(null);
  const [sidebarWidth, setWidth] = useState(() => {
    const w = readStored(WIDTH_KEY, Number, SIDEBAR_DEFAULT);
    return Number.isFinite(w) ? Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, w)) : SIDEBAR_DEFAULT;
  });
  // The choice made in a wide window (saved) and a temporary expand in a narrow one (not saved)
  // are kept apart. Saving an automatic collapse as the choice would leave the Sidebar collapsed
  // after the window is widened again.
  const [userCollapsed, setUserCollapsed] = useState(() =>
    readStored(COLLAPSED_KEY, (v) => v === "1", false));
  const [detailsShown, setDetailsShown] = useState(false);
  const narrowWithDetails = useMedia(NARROW_WITH_DETAILS);
  const narrowAlone = useMedia(NARROW_ALONE);
  const narrow = detailsShown ? narrowWithDetails : narrowAlone;
  const [yielded, setSidebarYield] = useState(false);
  // A manual expand in a narrow window, or on a screen the Sidebar yields to, lasts only until
  // that condition ends or starts again.
  const auto = narrow || yielded;
  const [autoOpen, setAutoOpen] = useState(false);
  useEffect(() => setAutoOpen(false), [auto]);
  const sidebarCollapsed = auto ? !autoOpen : userCollapsed;
  const setSidebarCollapsed = useCallback(
    (v: boolean) => (auto ? setAutoOpen(!v) : setUserCollapsed(v)), [auto]);
  const setSidebarWidth = useCallback(
    (w: number) => setWidth(Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(w)))), []);
  useEffect(() => writeStored(WIDTH_KEY, String(sidebarWidth)), [sidebarWidth]);
  useEffect(() => writeStored(COLLAPSED_KEY, userCollapsed ? "1" : "0"), [userCollapsed]);

  const refreshFolders = useCallback(async () => {
    const uid = session().user?.id ?? null;
    try {
      setFolders((await api<List<Folder>>("/folders")).items);
      setFoldersFor(uid);
      setFoldersState("ready");
    } catch {
      setFoldersFor(uid); // a failure belongs to this user too; otherwise it would stay "loading"
      setFoldersState("error");
    }
  }, []);

  const ensureFolders = useCallback(
    (token: string) => {
      if (loadedIn.current === token) return;
      loadedIn.current = token;
      setFolders([]);
      setFoldersState("loading");
      void refreshFolders();
    },
    [refreshFolders],
  );

  const value = useMemo(
    () => ({
      folders, foldersState, foldersFor, refreshFolders, ensureFolders,
      sidebarWidth, setSidebarWidth, sidebarCollapsed, setSidebarCollapsed, setDetailsShown,
      setSidebarYield,
    }),
    [folders, foldersState, foldersFor, refreshFolders, ensureFolders, sidebarWidth, setSidebarWidth,
      sidebarCollapsed, setSidebarCollapsed],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useShell(): ShellState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useShell outside ShellProvider");
  // Right after signing in as someone else, the previous user's list is still here. Until the
  // Sidebar reloads it, report it as loading, so that no screen opens the previous user's root.
  const { foldersFor, ...rest } = v;
  if (foldersFor !== (session().user?.id ?? null)) return { ...rest, folders: [], foldersState: "loading" };
  return rest;
}
