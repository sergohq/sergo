import { useEffect, useRef } from "react";
import { Navigate, Outlet, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { session, whenSessionExpires } from "./api/client";
import { Sidebar } from "./components/Sidebar";
import { ShellProvider } from "./components/ShellContext";
import { TopStrip } from "./components/TopStrip";
import { NoticePopups, NoticesProvider } from "./components/Notices";
import Login from "./screens/Login";
import Signup from "./screens/Signup";
import SetPassword from "./screens/SetPassword";
import Setup from "./screens/Setup";
import ConfirmEmail from "./screens/ConfirmEmail";
import EmailLink from "./screens/EmailLink";
import OAuthReturn from "./screens/OAuthReturn";
import ResetPassword from "./screens/ResetPassword";
import Drive from "./screens/drive/Drive";
import DocumentDetail from "./screens/DocumentDetail";
import Search from "./screens/Search";
import AgentKeys from "./screens/agentKeys/AgentKeys";
import KeysGuide from "./screens/KeysGuide";
import Account from "./screens/Account";
import AdminUsers from "./screens/admin/Users";
import AdminSearchSettings from "./screens/admin/searchIndex/SearchSettings";
import AdminPresets from "./screens/admin/Presets";
import AdminModels from "./screens/admin/models/Models";
import AdminProcessors from "./screens/admin/Processors";
import AdminFolders from "./screens/admin/Folders";
import AdminKeys from "./screens/admin/Keys";
import AdminSettings from "./screens/admin/Settings";
import AdminAudit from "./screens/admin/Audit";
import AdminNotices from "./screens/admin/Notices";

/**
 * The search box in the top strip is shown everywhere outside Admin: the Sidebar has no Search
 * entry, so it is the only way into search. It is hidden in Admin because a search always runs in
 * the admin's own scope, so an admin browsing someone else's documents would not find them.
 */
const searchOn = (path: string) => !path.startsWith("/admin");

/**
  * Two columns: the Sidebar on the left on every screen, the top strip and the body on the right.
  * `flush` is for explorer-style screens, whose body splits into panes that scroll on their own and
  * use the full width. Reading screens keep a centered column (--page-max): a settings form
  * stretched over 1900px is harder to read.
 */
function Shell({ children, flush }: { children: React.ReactNode; flush?: boolean }) {
  const { user } = session();
  const loc = useLocation();
  // Remember where a link pointed so that Login can go there after sign-in (it reads state.from).
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
  // Until a new password is set the server refuses everything else. Redirect before each screen
  // shows "Couldn't load".
  if (user.password_change_required)
    return <Navigate to="/set-password" replace state={{ from: loc.pathname + loc.search }} />;
  return (
    <div className="shell">
      <Sidebar />
      <div className="shell-right">
        <TopStrip search={searchOn(loc.pathname)} />
        <main className={flush ? "body body--flush" : "body"}>
          {flush ? children : <div className="page">{children}</div>}
        </main>
      </div>
      <NoticePopups />
    </div>
  );
}

function AdminOnly({ children, flush }: { children: React.ReactNode; flush?: boolean }) {
  const { user } = session();
  if (user?.role !== "admin")
    return (
      <Shell>
        <div className="card">
          <h2>Not found</h2>
          <p className="hint">
            This page doesn't exist, or you don't have access to it.
          </p>
        </div>
      </Shell>
    );
  return <Shell flush={flush}>{children}</Shell>;
}

/** Sends the user to the login screen when the session ends, and back to the same place after. */
function SessionExpiry() {
  const nav = useNavigate();
  const loc = useLocation();
  const here = useRef(loc);
  here.current = loc;
  useEffect(() => {
    whenSessionExpires((was) => {
      const l = here.current;
      if (l.pathname === "/login") return;
      const state = { from: l.pathname + l.search, by: was?.id, expired: true };
      nav("/login", { replace: true, state });
    });
    return () => whenSessionExpires(null);
  }, [nav]);
  return null;
}

/**
  * When a dialog or menu closes and focus falls to body, returns it to where it was before. For a
  * dialog opened from a menu item, Mantine tries to restore focus to that item, which is already
  * gone. Without this, keyboard users would have to start again from the first Tab stop.
 */
function FocusKeeper() {
  useEffect(() => {
    let last: HTMLElement | null = null;
    const overlay = (el: Element) => !!el.closest('[role="dialog"],[role="menu"],.mantine-Popover-dropdown');
    const onIn = (e: FocusEvent) => {
      const t = e.target as HTMLElement;
      if (t !== document.body && !overlay(t)) last = t;
    };
    const check = () => setTimeout(() => {
      if (document.activeElement === document.body && last?.isConnected) last.focus();
    }, 0);
    // Tooltips are portals too, so react only when a dialog or menu is removed. Otherwise focus
    // dropped by clicking an empty area would be restored as well.
    const isOverlay = (n: Node) => n instanceof Element
      && (n.matches('[role="dialog"],[role="menu"]') || !!n.querySelector('[role="dialog"],[role="menu"]'));
    const watch = new MutationObserver((ms) => {
      if (ms.some((m) => [...m.removedNodes].some(isOverlay))) check();
    });
    document.addEventListener("focusin", onIn);
    // Mantine keeps portal nodes under body and sometimes reuses them, so watch the subtree.
    watch.observe(document.body, { childList: true, subtree: true });
    return () => { document.removeEventListener("focusin", onIn); watch.disconnect(); };
  }, []);
  return null;
}

export default function App() {
  return (
    <ShellProvider>
      <NoticesProvider>
        <SessionExpiry />
        <FocusKeeper />
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/signup" element={<Signup />} />
          {/* Links sent by email. The token is in the URL fragment (after #). */}
          <Route path="/signup/confirm" element={<ConfirmEmail />} />
          <Route path="/login/link" element={<EmailLink />} />
          <Route path="/login/oauth" element={<OAuthReturn />} />
          <Route path="/reset-password" element={<ResetPassword />} />
          <Route path="/set-password" element={<SetPassword />} />
          <Route path="/setup" element={<Setup />} />
          <Route path="/" element={<Navigate to="/documents" replace />} />
          <Route path="/documents" element={<Shell flush><Drive /></Shell>} />
          <Route path="/documents/:id" element={<Shell flush><DocumentDetail /></Shell>} />
          <Route path="/search" element={<Shell flush><Search /></Shell>} />
          <Route path="/keys" element={<Shell flush><AgentKeys /></Shell>} />
          <Route path="/keys/guide" element={<Shell><KeysGuide /></Shell>} />
          <Route path="/scopes" element={<Navigate to="/keys" replace />} />
          {/* There is no key detail screen. Old links open API keys with that key selected. */}
          <Route path="/scopes/:id" element={<ScopeRedirect />} />
          {/* Old addresses of the Account screen. */}
          <Route path="/mine" element={<Navigate to="/account" replace />} />
          <Route path="/settings" element={<Navigate to="/account" replace />} />
          <Route path="/account" element={<Shell flush><Account /></Shell>} />
          {/* The Admin navigation is part of the Sidebar; this route only checks the role and
              provides the outlet. Admin screens are explorer-style like Agent keys, so they use
              the full width. */}
          <Route path="/admin" element={<AdminOnly flush><Outlet /></AdminOnly>}>
            <Route index element={<Navigate to="/admin/users" replace />} />
            <Route path="users" element={<AdminUsers />} />
            <Route path="folders" element={<AdminFolders />} />
            <Route path="keys" element={<AdminKeys />} />
            <Route path="notices" element={<AdminNotices />} />
            <Route path="search" element={<AdminSearchSettings />} />
            <Route path="presets" element={<AdminPresets />} />
            <Route path="methods" element={<Navigate to="/admin/presets" replace />} />
            <Route path="models" element={<AdminModels />} />
            {/* Credits are part of Users; the old address redirects there. */}
            <Route path="credits" element={<Navigate to="/admin/users" replace />} />
            <Route path="processors" element={<AdminProcessors />} />
            <Route path="processing" element={<Navigate to="/admin/processors" replace />} />
            <Route path="index" element={<Navigate to="/admin/search" replace />} />
            <Route path="audit" element={<AdminAudit />} />
            <Route path="settings" element={<AdminSettings />} />
          </Route>
        </Routes>
      </NoticesProvider>
    </ShellProvider>
  );
}

function ScopeRedirect() {
  const { id } = useParams();
  return <Navigate to={`/keys?select=${id}`} replace />;
}
