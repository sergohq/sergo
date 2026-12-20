import { useEffect, useState } from "react";
import { NavLink, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  Avatar, Menu, Text, TextInput, UnstyledButton,
} from "@mantine/core";
import {
  IconChevronDown, IconLogout, IconSearch, IconUserCircle,
} from "@tabler/icons-react";
import { signOut, useSessionUser } from "../api/client";
import { initials } from "./Principal";

/**
  * The top strip of the right column. The search box is shown only outside Admin (`search`); the
  * rest is always there. Enter in the search box goes to /search: the Search screen alone runs
  * searches.
 */
export function TopStrip({ search }: { search: boolean }) {
  const user = useSessionUser();
  const nav = useNavigate();
  const loc = useLocation();
  const [params] = useSearchParams();
  const onSearch = loc.pathname === "/search";
  const [q, setQ] = useState(onSearch ? params.get("q") ?? "" : "");
  // Going back to an earlier search restores its query in the box. Leaving the search screen
  // clears it. Changing folders on the documents screen (only params change) keeps what was typed.
  const urlQ = onSearch ? params.get("q") ?? "" : "";
  useEffect(() => { setQ(urlQ); }, [loc.pathname, urlQ]);

  if (!user) return null;

  return (
    <header className="topstrip">
      <div className="topstrip-search">
        {search && (
          <TextInput className="search-box" size="md" radius="xl" variant="filled"
            placeholder="Search inside documents" aria-label="Search inside documents"
            leftSection={<IconSearch size={18} stroke={1.8} />} value={q}
            onChange={(e) => setQ(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
              const s = q.trim();
              if (!s) return;
              // Changing only the query on the search screen keeps the chosen scope and the
              // "As" key, which are in the URL.
              const next = new URLSearchParams(onSearch ? params : undefined);
              next.set("q", s);
              nav(`/search?${next}`);
            }} />
        )}
      </div>

      <Menu position="bottom-end" width={220} shadow="md">
        <Menu.Target>
          <UnstyledButton className="user-button" aria-label="Account menu">
            <Avatar size={28} radius="xl" color="gray">
              <Text size="xs" fw={600}>{initials(user.name)}</Text>
            </Avatar>
            {/* truncate hides what overflows the line box, so a line height of 1 would cut off the
                descenders of g, j, p, y */}
            <Text size="sm" fw={500} lh={1.4} maw={140} truncate className="user-name">{user.name}</Text>
            <IconChevronDown size={14} stroke={2} />
          </UnstyledButton>
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Label>
            <Text size="xs" truncate>{user.username}</Text>
          </Menu.Label>
          {/* Everything about the user's own account is in one menu, and only that: Docs is at
              the bottom of the sidebar, which is always on screen. */}
          <Menu.Item component={NavLink} to="/account" leftSection={<IconUserCircle size={16} stroke={1.6} />}>
            Account
          </Menu.Item>
          <Menu.Divider />
          <Menu.Item leftSection={<IconLogout size={16} stroke={1.6} />}
            onClick={() => { signOut(); nav("/login"); }}>
            Sign out
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </header>
  );
}
