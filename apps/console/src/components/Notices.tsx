import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Anchor, Button, CloseButton, Modal, Text } from "@mantine/core";
import {
  IconAlertTriangle, IconArrowRight, IconExternalLink, IconInfoCircle, IconSpeakerphone,
} from "@tabler/icons-react";
import { api, session } from "../api/client";
import { date } from "../lib/format";
import type { List, Notice, NoticeKind } from "../api/types";
import "./notices.css";

/**
  * Notices: a dialog after sign-in (popup) and a bar above the document list (banner). The server
  * decides what to show (GET /me/notices). Read and dismissed marks are kept in this browser, per
  * user, so a notice appears once more on another device.
 */

/** Fired after a change in Admin › Notices, so the user's own notices are refetched at once. */
export const NOTICES_CHANGED = "sergo:notices-changed";
const REFRESH_MS = 5 * 60_000;

type Marks = { seen: string[]; dismissed: string[] };
const NO_MARKS: Marks = { seen: [], dismissed: [] };
const marksKey = (uid: string) => `sergo.notices.${uid}`;

function readMarks(uid: string): Marks {
  try {
    const v = JSON.parse(localStorage.getItem(marksKey(uid)) ?? "null");
    return v && Array.isArray(v.seen) && Array.isArray(v.dismissed) ? v : NO_MARKS;
  } catch {
    return NO_MARKS;
  }
}
function writeMarks(uid: string, m: Marks) {
  try { localStorage.setItem(marksKey(uid), JSON.stringify(m)); } catch { /* shown once more */ }
}

const inPopup = (n: Notice) => n.placement !== "banner";
const inBanner = (n: Notice) => n.placement !== "popup";

interface Notices {
  /** To show in the dialog: notices written by an admin that are not read yet. */
  popups: Notice[];
  /**
   * To show in the banner, in the order the server gave (non-dismissible, warnings, newest). The
   * screen shows only the first.
   */
  banners: Notice[];
  /** Starts loading that user's notices. Called again when the user changes. */
  ensure: (uid: string) => void;
  markSeen: (ids: string[]) => void;
  dismiss: (id: string) => void;
}

const Ctx = createContext<Notices | null>(null);

/**
 * Mounted once in App so that moving between screens does not refetch: Shell is rendered anew
 * for every screen.
 */
export function NoticesProvider({ children }: { children: React.ReactNode }) {
  const [uid, setUid] = useState<string | null>(null);
  const [items, setItems] = useState<Notice[]>([]);
  const [marks, setMarks] = useState<Marks>(NO_MARKS);
  const uidRef = useRef<string | null>(null);

  const load = useCallback(async () => {
    const who = uidRef.current;
    if (!who) return;
    try {
      const got = (await api<List<Notice>>("/me/notices")).items;
      if (uidRef.current !== who) return;
      setItems(got);
      // Drop marks of notices that are gone. They do not pile up, and a system notice that clears
      // and comes back is shown again.
      const live = new Set(got.map((n) => n.id));
      setMarks((m) => {
        const keep = (ids: string[]) => ids.filter((id) => live.has(id));
        const next = { seen: keep(m.seen), dismissed: keep(m.dismissed) };
        writeMarks(who, next);
        return next;
      });
    } catch { /* On failure keep what was shown: notices must not break the screen. */ }
  }, []);

  const ensure = useCallback((next: string) => {
    if (uidRef.current === next) return;
    uidRef.current = next;
    setUid(next);
    setItems([]);
    setMarks(readMarks(next));
    void load();
  }, [load]);

  useEffect(() => {
    const again = () => void load();
    const t = setInterval(again, REFRESH_MS);
    window.addEventListener("focus", again);
    window.addEventListener(NOTICES_CHANGED, again);
    return () => {
      clearInterval(t);
      window.removeEventListener("focus", again);
      window.removeEventListener(NOTICES_CHANGED, again);
    };
  }, [load]);

  const mark = useCallback((field: keyof Marks, ids: string[]) => setMarks((m) => {
    const next = { ...m, [field]: [...new Set([...m[field], ...ids])] };
    if (uidRef.current) writeMarks(uidRef.current, next);
    return next;
  }), []);

  const value = useMemo<Notices>(() => {
    // Right after signing in as someone else, do not show the previous user's notices.
    const mine = uid === (session().user?.id ?? null) ? items : [];
    return {
      popups: mine.filter((n) => inPopup(n) && n.created_by && !marks.seen.includes(n.id)),
      banners: mine.filter((n) => inBanner(n) && (!n.dismissible || !marks.dismissed.includes(n.id))),
      ensure,
      markSeen: (ids) => mark("seen", ids),
      dismiss: (id) => mark("dismissed", [id]),
    };
  }, [uid, items, marks, ensure, mark]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

function useNotices(): Notices {
  const v = useContext(Ctx);
  if (!v) throw new Error("useNotices outside NoticesProvider");
  return v;
}

function KindIcon({ kind, size }: { kind: NoticeKind; size: number }) {
  return kind === "warning"
    ? <IconAlertTriangle size={size} stroke={1.8} />
    : <IconInfoCircle size={size} stroke={1.8} />;
}

/**
 * A blank line starts a paragraph and lines starting with "- " form a list. Notices are written
 * by admins, so these two are enough.
 */
function NoticeBody({ text }: { text: string }) {
  if (!text) return null;
  return (
    <div className="notice-body">
      {text.split(/\n\s*\n/).map((block, i) => {
        const lines = block.split("\n");
        return lines.every((l) => l.startsWith("- "))
          ? <ul key={i}>{lines.map((l, j) => <li key={j}>{l.slice(2)}</li>)}</ul>
          : <p key={i}>{block}</p>;
      })}
    </div>
  );
}

/** One or two lines for the banner: joins the lines and drops the list marks. */
const summary = (text: string) => text.replace(/^- /gm, "").replace(/\s*\n\s*/g, " ").trim();

const external = (url: string) => !url.startsWith("/");

/** True when the link points to the current place, so that Trash does not offer "Open Trash". */
function isHere(url: string, loc: { pathname: string; search: string }): boolean {
  if (external(url)) return false;
  const u = new URL(url, window.location.origin);
  const here = new URLSearchParams(loc.search);
  return u.pathname === loc.pathname && [...u.searchParams].every(([k, v]) => here.get(k) === v);
}

/**
 * The notice dialog. With several notices, Next steps through them, and "Got it" on the last one
 * (or ✕) marks them all as read. The preview in Admin › Notices uses it too.
 */
export function NoticeDialog({ notices, onDone }: { notices: Notice[]; onDone: () => void }) {
  const [i, setI] = useState(0);
  const navigate = useNavigate();
  const n = notices[Math.min(i, notices.length - 1)];
  if (!n) return null;
  const last = i >= notices.length - 1;
  const url = n.link_url;
  return (
    <Modal opened onClose={onDone} size={480} padding={0} radius="lg" withCloseButton={false}
      aria-labelledby="notice-title">
      <div className="notice-modal">
        <div className="notice-modal-top">
          <span className="notice-mark" data-kind={n.kind}>
            {n.kind === "warning"
              ? <KindIcon kind="warning" size={20} /> : <IconSpeakerphone size={20} stroke={1.8} />}
          </span>
          <CloseButton aria-label="Close" onClick={onDone} />
        </div>
        <h2 id="notice-title" className="notice-title">{n.title}</h2>
        <Text size="xs" c="dimmed" mt={4}>
          {[n.created_by?.name, n.starts_at && date(n.starts_at)].filter(Boolean).join(" · ")}
        </Text>
        <NoticeBody text={n.body} />
        {url && (external(url) ? (
          <Anchor href={url} target="_blank" rel="noopener noreferrer" size="sm" fw={500} className="notice-link">
            {n.link_label} <IconExternalLink size={14} stroke={2} />
          </Anchor>
        ) : (
          <Anchor component="button" type="button" size="sm" fw={500} className="notice-link"
            onClick={() => { onDone(); navigate(url); }}>
            {n.link_label} <IconArrowRight size={14} stroke={2} />
          </Anchor>
        ))}
      </div>
      <div className="notice-modal-foot">
        {notices.length > 1 && (
          <span className="notice-dots" role="img" aria-label={`${i + 1} of ${notices.length}`}>
            {notices.map((x, j) => <span key={x.id} data-on={j === i || undefined} />)}
          </span>
        )}
        <div style={{ flex: 1 }} />
        {i > 0 && <Button variant="default" onClick={() => setI(i - 1)}>Back</Button>}
        <Button data-autofocus onClick={() => (last ? onDone() : setI(i + 1))}>
          {last ? "Got it" : "Next"}
        </Button>
      </div>
    </Modal>
  );
}

/**
  * Shows unread notices in a dialog when the console opens and when the window regains focus.
  * Showing them only right after sign-in would miss people who stay signed in for days. It lives
  * inside Shell, so it does not appear on the sign-in and password screens.
 */
export function NoticePopups() {
  const { user } = session();
  const { popups, ensure, markSeen } = useNotices();
  const [showing, setShowing] = useState<Notice[] | null>(null);
  useEffect(() => { if (user) ensure(user.id); }, [user?.id, ensure]);
  // Notices that arrive while the dialog is open wait for the next round, so the order of the
  // ones being stepped through does not change.
  useEffect(() => { if (!showing && popups.length) setShowing(popups); }, [popups, showing]);
  if (!showing) return null;
  return (
    <NoticeDialog notices={showing}
      onDone={() => { markSeen(showing.map((n) => n.id)); setShowing(null); }} />
  );
}

/** The bar above the document list, one notice at a time. Dismissing it brings up the next. */
export function NoticeBanner() {
  const { banners, dismiss } = useNotices();
  const loc = useLocation();
  const [open, setOpen] = useState<Notice | null>(null);
  const n = banners[0];
  if (!n) return null;
  const url = n.link_url && !isHere(n.link_url, loc) ? n.link_url : null;
  const action = { variant: "subtle", color: "accent", size: "compact-sm", radius: "xl" } as const;
  return (
    <>
      <div className="notice-banner" data-kind={n.kind} role="status">
        <span className="notice-banner-icon"><KindIcon kind={n.kind} size={20} /></span>
        <div className="notice-banner-text">
          <div className="notice-banner-title">{n.title}</div>
          {n.body && <div className="notice-banner-sub">{summary(n.body)}</div>}
        </div>
        <div className="notice-banner-actions">
          {url && (external(url) ? (
            <Button {...action} component="a" href={url} target="_blank" rel="noopener noreferrer">
              {n.link_label}
            </Button>
          ) : (
            <Button {...action} component={Link} to={url}>{n.link_label}</Button>
          ))}
          {/* Only a line or two of an admin's text fits in the banner; the dialog has the full
              text. */}
          {n.created_by && n.body && <Button {...action} onClick={() => setOpen(n)}>Details</Button>}
          {n.dismissible && <CloseButton aria-label="Dismiss" radius="xl" onClick={() => dismiss(n.id)} />}
        </div>
      </div>
      {open && <NoticeDialog notices={[open]} onDone={() => setOpen(null)} />}
    </>
  );
}
