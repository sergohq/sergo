import { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { Badge, Menu, Text, Tooltip, UnstyledButton } from "@mantine/core";
import {
  IconArrowUpRight, IconBook, IconChevronRight, IconFolder, IconKey, IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand, IconShieldCog, IconTrash, IconUsers,
} from "@tabler/icons-react";
import { api, session } from "../api/client";
import type { List } from "../api/types";
import type { AdminUser } from "../api/types";
import { USERS_CHANGED } from "../screens/admin/parts";
import { FolderTree, isRoot, isShared } from "./FolderTree";
import { ScreenState } from "./ScreenState";
import { useDocsUrl } from "./DocsLink";
import { SergoLockup, SergoMark } from "./SergoMark";
import { SIDEBAR_DEFAULT, useShell } from "./ShellContext";

/**
 * The Admin entries, grouped by kind with a thin divider between groups: people and access,
 * processing, search and the install. The group `label` is not rendered: subheadings added rows
 * without being read.
 */
const ADMIN_SECTIONS: { label: string; items: { to: string; label: string; hint: string }[] }[] = [
  { label: "People & access", items: [
    { to: "/admin/users", label: "Users", hint: "Who can sign in and their credits — approve sign-ups, grant credits, switch off people who left" },
    { to: "/admin/keys", label: "Keys", hint: "Every agent and personal key — change owners, revoke" },
    { to: "/admin/notices", label: "Notices", hint: "Announcements people see after signing in and above their documents" },
    { to: "/admin/audit", label: "Audit", hint: "Who did what — people and keys" },
  ] },
  { label: "Processing", items: [
    { to: "/admin/presets", label: "Processing presets", hint: "What files are processed with — presets and their rules" },
    { to: "/admin/processors", label: "Processors", hint: "What the containers can do, their instances, and the queue" },
    { to: "/admin/models", label: "Models", hint: "Language models that read pages — providers, prices, tokens per page" },
  ] },
  { label: "Search & install", items: [
    { to: "/admin/search", label: "Search index", hint: "What search runs on — build, compare and switch" },
    { to: "/admin/settings", label: "Settings", hint: "How this install behaves — sign-up, sessions, retention, credits" },
  ] },
];


/**
  * The number of sign-ups waiting for approval, for admins only, so an admin sees it before
  * opening Users. Recounted on navigation, when the window regains focus and every minute:
  * sign-ups are rare, so that is enough.
 */
function useWaitingSignups(admin: boolean, path: string): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!admin) return;
    let live = true;
    const count = () => api<List<AdminUser>>("/admin/users")
      .then((r) => { if (live) setN(r.items.filter((u) => u.status === "pending").length); })
      .catch(() => {});
    count();
    const t = setInterval(count, 60_000);
    window.addEventListener("focus", count);
    window.addEventListener(USERS_CHANGED, count);
    return () => {
      live = false; clearInterval(t);
      window.removeEventListener("focus", count);
      window.removeEventListener(USERS_CHANGED, count);
    };
  }, [admin, path]);
  return n;
}

/**
 * Dragging below this width collapses the Sidebar. A width that leaves only a few letters of
 * each folder name is of no use.
 */
const COLLAPSE_AT = 150;

/**
  * One navigation row. In the collapsed rail only the icon stays and the label moves to a tooltip
  * on the right. The markup is the same and CSS hides the text, so the expanded and collapsed
  * states do not turn into two separate lists.
 */
function SideLink({ to, icon, label, active, collapsed, title }: {
  to: string; icon: React.ReactNode; label: string; active?: boolean; collapsed: boolean;
  title?: string;
}) {
  // Views that share a path (Shared, Trash) cannot be told apart by path, so the caller decides
  // `active`. This is not a NavLink because NavLink adds "active" by path alone even to a string
  // className, and a function className cannot be passed because Tooltip overwrites it.
  const loc = useLocation();
  const on = active ?? loc.pathname.startsWith(to.split("?")[0]);
  const link = (
    <Link to={to} title={collapsed ? undefined : title} aria-label={collapsed ? label : undefined}
      className={on ? "side-item active" : "side-item"} aria-current={on ? "page" : undefined}>
      {icon}
      <span className="side-label">{label}</span>
    </Link>
  );
  return collapsed
    ? <Tooltip label={label} position="right" withArrow>{link}</Tooltip>
    : link;
}

/**
  * The left navigation, on every screen. From the top: the brand; the user's folder tree, Shared
  * with me and Trash; after a divider, API keys; after another, the Admin group. There are no top
  * tabs: all navigation happens here. Dragging the right edge resizes it (a double click restores
  * the default width), and collapsing it leaves a rail of icons.
 */
export function Sidebar() {
  const docs = useDocsUrl();
  const { user, token } = session();
  const loc = useLocation();
  const [params] = useSearchParams();
  const nav = useNavigate();
  const {
    folders, foldersState, refreshFolders, ensureFolders,
    sidebarWidth, setSidebarWidth, sidebarCollapsed: collapsed, setSidebarCollapsed,
  } = useShell();
  const drag = useRef<{ x: number; w: number } | null>(null);

  useEffect(() => { if (user && token) ensureFolders(token); }, [user, token, ensureFolders]);

  // The tree selection and the Shared and Trash highlights only mean something on the documents
  // screen. Inside someone else's folder, which the tree does not have, Shared with me is
  // highlighted.
  const onDocs = loc.pathname === "/documents";
  const view = onDocs ? params.get("view") : null;
  const inTrash = view === "trash";
  const folderParam = onDocs && !view ? params.get("folder") : null;
  const inShared = view === "shared" || (!!folderParam && isShared(folders, folderParam));
  const selectedFolder = inShared ? null : folderParam;

  // The Admin group is expanded while inside Admin and stays expanded after leaving. It collapses
  // only by hand.
  const inAdmin = loc.pathname.startsWith("/admin");
  const waiting = useWaitingSignups(user?.role === "admin", loc.pathname);
  const waitingBadge = waiting > 0 && (
    <Badge size="xs" circle color="red" className="side-count" aria-label={`${waiting} waiting for approval`}>
      {waiting}
    </Badge>
  );
  const [adminOpen, setAdminOpen] = useState(inAdmin);
  useEffect(() => { if (inAdmin) setAdminOpen(true); }, [inAdmin]);

  if (!user) return null;

  const icon = (I: typeof IconKey) => <I size={18} stroke={1.6} className="side-icon" />;
  const root = folders.find(isRoot);
  // The rail has no tree: anywhere in the user's own folders, My documents is highlighted.
  const inMine = onDocs && !view && !inShared;

  return (
    <aside className={collapsed ? "sidebar collapsed" : "sidebar"}
      style={collapsed ? undefined : { width: sidebarWidth }}>
      <div className="brand-row">
        <NavLink to="/documents" className="brand" aria-label={collapsed ? "Sergo" : undefined}>
          {collapsed ? <SergoMark size={22} /> : <SergoLockup size={22} />}
        </NavLink>
      </div>

      <nav className="side-nav" aria-label="Main">
        {collapsed ? (
          <SideLink collapsed to={root ? `/documents?folder=${root.id}` : "/documents"}
            icon={icon(IconFolder)} label="My documents" active={inMine} />
        ) : (
          <div className="side-tree">
            {foldersState === "loading" ? (
              <ScreenState status="loading" />
            ) : foldersState === "error" ? (
              <ScreenState status="error" title="Couldn't load folders" onRetry={() => refreshFolders()} />
            ) : folders.length === 0 ? (
              <Text size="sm" c="dimmed" px="sm" py={6}>No folders yet</Text>
            ) : (
              <FolderTree folders={folders} selected={selectedFolder} initialExpanded={false}
                mounts={false} reveal={false} onSelect={(id) => nav(`/documents?folder=${id}`)} />
            )}
          </div>
        )}

        <SideLink collapsed={collapsed} to="/documents?view=shared" icon={icon(IconUsers)}
          label="Shared with me" active={inShared} />
        <SideLink collapsed={collapsed} to="/documents?view=trash" icon={icon(IconTrash)}
          label="Trash" active={inTrash} />

        <hr className="side-divider" />
        <SideLink collapsed={collapsed} to="/keys" icon={icon(IconKey)} label="Agent keys" />

        {user.role === "admin" && <hr className="side-divider" />}
        {user.role === "admin" && (collapsed ? (
          // The rail has no room to expand, so a menu opens to the right.
          <Menu position="right-start" offset={8} width={200} shadow="md">
            <Menu.Target>
              <UnstyledButton className={inAdmin ? "side-item active" : "side-item"} aria-label="Admin">
                {icon(IconShieldCog)}
                {waitingBadge}
              </UnstyledButton>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Label>Admin</Menu.Label>
              {ADMIN_SECTIONS.map((s, n) => (
                <div key={s.label}>
                  {n > 0 && <Menu.Divider />}
                  {s.items.map((i) => (
                    <Menu.Item key={i.to} component={NavLink} to={i.to} title={i.hint}
                      rightSection={i.to === "/admin/users" ? waitingBadge : null}>{i.label}</Menu.Item>
                  ))}
                </div>
              ))}
            </Menu.Dropdown>
          </Menu>
        ) : (
          <div className="side-group">
            <UnstyledButton className={inAdmin && !adminOpen ? "side-item active" : "side-item"}
              onClick={() => setAdminOpen((v) => !v)} aria-expanded={adminOpen}>
              {icon(IconShieldCog)}
              <span className="side-label">Admin</span>
              {!adminOpen && waitingBadge}
              <IconChevronRight size={14} stroke={2} className="side-caret"
                style={{ transform: adminOpen ? "rotate(90deg)" : "none" }} />
            </UnstyledButton>
            {adminOpen && (
              <div className="side-group-items">
                {ADMIN_SECTIONS.map((s, n) => (
                  <div key={s.label} className="side-section">
                    {n > 0 && <hr className="side-section-rule" />}
                    {s.items.map((i) => (
                      <NavLink key={i.to} to={i.to} className="side-item" title={i.hint}>
                        {i.label}
                        {i.to === "/admin/users" && waitingBadge}
                      </NavLink>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
      </nav>

      <div className="side-foot">
        {/* The user docs. Only in the account menu they are hard to find, so they also get a place
            that is always visible. */}
        {docs && (collapsed ? (
          <Tooltip label="Docs" position="right" withArrow>
            <a className="side-item" href={docs} target="_blank" rel="noopener" aria-label="Docs">
              <IconBook size={18} stroke={1.6} className="side-icon" />
            </a>
          </Tooltip>
        ) : (
          <a className="side-item" href={docs} target="_blank" rel="noopener">
            <IconBook size={18} stroke={1.6} className="side-icon" />
            <span className="side-label">Docs</span>
            <IconArrowUpRight size={14} stroke={1.8} className="side-caret" />
          </a>
        ))}
        {collapsed ? (
          <Tooltip label="Expand sidebar" position="right" withArrow>
            <UnstyledButton className="side-item" aria-label="Expand sidebar"
              onClick={() => setSidebarCollapsed(false)}>
              <IconLayoutSidebarLeftExpand size={18} stroke={1.6} className="side-icon" />
            </UnstyledButton>
          </Tooltip>
        ) : (
          <UnstyledButton className="side-item" onClick={() => setSidebarCollapsed(true)}>
            <IconLayoutSidebarLeftCollapse size={18} stroke={1.6} className="side-icon" />
            <span className="side-label">Collapse sidebar</span>
          </UnstyledButton>
        )}
      </div>

      {!collapsed && (
        <div className="sidebar-resizer" role="separator" aria-orientation="vertical"
          aria-label="Resize sidebar" aria-valuenow={sidebarWidth} tabIndex={0}
          title="Drag to resize · double-click to reset"
          onPointerDown={(e) => {
            e.preventDefault();
            e.currentTarget.setPointerCapture(e.pointerId);
            drag.current = { x: e.clientX, w: sidebarWidth };
            document.body.classList.add("resizing-sidebar");
          }}
          onPointerMove={(e) => {
            if (!drag.current) return;
            const w = drag.current.w + e.clientX - drag.current.x;
            if (w < COLLAPSE_AT) {
              drag.current = null;
              document.body.classList.remove("resizing-sidebar");
              setSidebarCollapsed(true);
            } else setSidebarWidth(w);
          }}
          onPointerUp={() => { drag.current = null; document.body.classList.remove("resizing-sidebar"); }}
          onPointerCancel={() => { drag.current = null; document.body.classList.remove("resizing-sidebar"); }}
          onDoubleClick={() => setSidebarWidth(SIDEBAR_DEFAULT)}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") setSidebarWidth(sidebarWidth - 16);
            else if (e.key === "ArrowRight") setSidebarWidth(sidebarWidth + 16);
          }} />
      )}
    </aside>
  );
}
