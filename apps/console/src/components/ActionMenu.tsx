import { useEffect, useRef } from "react";
import { ActionIcon, Menu, Text, Tooltip } from "@mantine/core";
import { IconDotsVertical } from "@tabler/icons-react";

/**
  * One action. The ⋮ menu, the context menu and the selection toolbar are all drawn from the same
  * list, because two copies would drift apart. Only the rendering differs by place.
 */
export interface Action {
  key: string;
  label: string;
  run: () => void;
  icon?: React.ReactNode;
  danger?: boolean;
  /** Why the action is unavailable. A locked item states its reason in place. */
  disabled?: string | false;
  /** Draw a divider before this item in menus. */
  divide?: boolean;
}

/**
  * Menu items. A locked item shows its reason on a second line under the label: Mantine's disabled
  * items take no pointer events, so a tooltip could not show it.
 */
export function ActionMenuItems({ actions }: { actions: Action[] }) {
  return (
    <>
      {actions.flatMap((a, i) => [
        ...(a.divide && i > 0 ? [<Menu.Divider key={`${a.key}-div`} />] : []),
        <Menu.Item key={a.key} leftSection={a.icon} disabled={!!a.disabled}
          color={a.danger ? "red" : undefined} onClick={a.run}>
          {a.label}
          {a.disabled && <Text size="xs" c="dimmed" lh={1.3} mt={2}>{a.disabled}</Text>}
        </Menu.Item>,
      ])}
    </>
  );
}

/**
 * Focuses the first item of a menu; Menu handles the arrow keys and Enter from there. The portal
 * mounts slightly late, so this retries for a few frames.
 */
function focusFirstItem(dropdown: { current: HTMLElement | null }, tries = 5) {
  requestAnimationFrame(() => {
    const item = dropdown.current?.querySelector<HTMLElement>("[data-menu-item]:not([data-disabled])");
    if (item) item.focus();
    else if (tries > 1) focusFirstItem(dropdown, tries - 1);
  });
}

/** The ⋮ button at the end of a row. Always visible. */
export function RowMenu({ label, actions, onOpen, skipTab }: {
  label: string;
  actions: Action[];
  /** Called when the menu opens. Used to select the row. */
  onOpen?: () => void;
  /**
   * For lists whose rows take the keyboard (arrow keys, Space, Shift+F10). A Tab stop on every ⋮
   * would cost one more key press per row.
   */
  skipTab?: boolean;
}) {
  // The focus trap is off: returning focus to ⋮ on close would blur, and so commit, the input
  // that "Rename" has just opened. Focus enters the first item only when the menu was opened by
  // keyboard, and Esc returns it to ⋮.
  const byKey = useRef(false);
  const target = useRef<HTMLButtonElement>(null);
  const dropdown = useRef<HTMLDivElement>(null);
  return (
    <Menu position="bottom-end" withinPortal trapFocus={false} returnFocus={false}
      onOpen={() => { onOpen?.(); if (byKey.current) focusFirstItem(dropdown); }}
      onClose={() => { byKey.current = false; }}>
      <Menu.Target>
        <ActionIcon ref={target} variant="subtle" color="gray" size="md" radius="xl" className="row-menu"
          aria-label={label} tabIndex={skipTab ? -1 : undefined} onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => { if (["Enter", " ", "ArrowDown"].includes(e.key)) byKey.current = true; }}>
          <IconDotsVertical size={16} stroke={1.8} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown ref={dropdown} onKeyDown={(e) => { if (e.key === "Escape") target.current?.focus(); }}>
        <ActionMenuItems actions={actions} />
      </Menu.Dropdown>
    </Menu>
  );
}

/**
  * The context menu, anchored to a 1×1 target at the cursor. Shift+F10 and the Menu key open it
  * too, so focus goes to the first item on open, and Esc returns it to where it was (usually the
  * row).
 */
export function ContextMenu({ at, onClose }: {
  at: { x: number; y: number; actions: Action[] } | null; onClose: () => void;
}) {
  if (!at) return null;
  return <OpenContextMenu at={at} onClose={onClose} />;
}

function OpenContextMenu({ at, onClose }: { at: { x: number; y: number; actions: Action[] }; onClose: () => void }) {
  const before = useRef(document.activeElement as HTMLElement | null);
  const dropdown = useRef<HTMLDivElement>(null);
  useEffect(() => focusFirstItem(dropdown), []);
  return (
    <Menu opened onClose={onClose} position="bottom-start" withinPortal
      transitionProps={{ duration: 0 }} offset={2} trapFocus={false} returnFocus={false}>
      <Menu.Target>
        <div style={{ position: "fixed", left: at.x, top: at.y, width: 1, height: 1 }} />
      </Menu.Target>
      <Menu.Dropdown ref={dropdown} onClick={onClose}
        onKeyDown={(e) => { if (e.key === "Escape") before.current?.focus(); }}>
        <ActionMenuItems actions={at.actions} />
      </Menu.Dropdown>
    </Menu>
  );
}

/**
  * An icon button of the selection toolbar; the label is its tooltip. A locked one is marked with
  * `data-disabled` instead of Mantine's disabled, which takes no pointer events and would leave no
  * place to say why it is unavailable.
 */
export function ToolbarIcon({ action }: { action: Action }) {
  const off = !!action.disabled;
  return (
    <Tooltip label={off ? action.disabled : action.label} withArrow multiline={off} w={off ? 240 : undefined}>
      <ActionIcon variant="subtle" color={action.danger && !off ? "red" : "gray"} size="lg" radius="xl"
        aria-label={action.label} data-disabled={off || undefined}
        onClick={(e) => { if (off) { e.preventDefault(); return; } action.run(); }}>
        {action.icon}
      </ActionIcon>
    </Tooltip>
  );
}
