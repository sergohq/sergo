import { useEffect, useMemo, useRef, useState } from "react";
import { Badge, Checkbox, Tree, useTree, type TreeNodeData } from "@mantine/core";
import { IconChevronRight, IconFolder, IconFolderOpen, IconUsers } from "@tabler/icons-react";
import type { Folder } from "../api/types";

/** Only the viewer's own root. Someone else's root shows by name. */
export const isRoot = (f: Folder) => f.own_root;
export const folderLabel = (f: Folder) => (isRoot(f) ? "My documents" : f.name);

/**
 * A user's tree has one root — "My documents" — holding only what lives under
 * it. Folders someone else owns and shares in (mounts) sit apart under
 * "Shared with me"; the physical tree is admin-only (All folders).
 */
/** Breadcrumb-style path, so a picker can say which "Policies" folder you picked. */
export function folderPath(folders: Folder[], id: string): string {
  const byId = new Map(folders.map((f) => [f.id, f]));
  const parts: string[] = [];
  let cur = byId.get(id);
  let top = cur;
  while (cur) {
    parts.unshift(folderLabel(cur));
    top = cur;
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
  }
  if (top && !isRoot(top)) parts.unshift("Shared with me");
  return parts.join(" / ");
}

export function mountsOf(folders: Folder[]): Folder[] {
  const ids = new Set(folders.map((f) => f.id));
  return folders.filter((f) => !isRoot(f) && (!f.parent_id || !ids.has(f.parent_id)));
}

/** The given folders and everything under them. A move must not target its own subtree. */
export function subtreeIds(folders: Folder[], roots: string[]): Set<string> {
  const out = new Set(roots);
  let grew = true;
  while (grew) {
    grew = false;
    for (const f of folders) {
      if (f.parent_id && out.has(f.parent_id) && !out.has(f.id)) { out.add(f.id); grew = true; }
    }
  }
  return out;
}

/**
 * True when the folder is inside one shared by someone else: walking up the visible ancestors
 * does not end at the viewer's own root.
 */
export function isShared(folders: Folder[], id: string): boolean {
  const byId = new Map(folders.map((f) => [f.id, f]));
  let cur = byId.get(id);
  while (cur?.parent_id && byId.has(cur.parent_id)) cur = byId.get(cur.parent_id);
  return !!cur && !isRoot(cur);
}

/**
 * The value of the "Shared with me" group row. It cannot collide with a folder id. In ScopePicker,
 * selecting it shows the items shared as single files.
 */
export const SHARED_NODE = "~shared";

function buildTreeData(folders: Folder[], withMounts: boolean, alwaysShared = false): TreeNodeData[] {
  const toNode = (f: Folder): TreeNodeData => ({
    value: f.id,
    label: folderLabel(f),
    children: folders.filter((c) => c.parent_id === f.id).map(toNode),
  });
  const myRoot = folders.find(isRoot);
  const mounts = withMounts ? mountsOf(folders) : [];
  return [
    ...(myRoot ? [toNode(myRoot)] : []),
    ...(mounts.length || alwaysShared
      ? [{ value: SHARED_NODE, label: "Shared with me", children: mounts.map(toNode) }] : []),
  ];
}

/**
 * Shared by the sidebar and the move dialog. The chevron is a real 16px
 * control that always reserves its column, so a folder with children reads as
 * one at a glance and leaf rows still line up.
 */
export interface TreeCheck {
  isChecked: (id: string) => boolean;
  /** Checked because an ancestor is — shown ticked but not editable here. */
  isDisabled: (id: string) => boolean;
  /** Not itself included, but something inside it is — shown as a dash. */
  isPartial?: (id: string) => boolean;
  onToggle: (id: string, next: boolean) => void;
}

export function FolderTree({
  folders,
  selected,
  onSelect,
  disabledIds,
  check,
  initialExpanded = true,
  mounts = true,
  reveal = true,
  sharedFiles = false,
}: {
  folders: Folder[];
  selected: string | null;
  onSelect: (id: string) => void;
  disabledIds?: Set<string>;
  check?: TreeCheck;
  /** false starts collapsed (Sidebar). The path to the selected folder is still expanded. */
  initialExpanded?: boolean;
  /**
   * false leaves out other people's folders (the "Shared with me" group). The Sidebar has its own
   * entry for them.
   */
  mounts?: boolean;
  /**
    * Whether to expand the ancestors when the selected folder is in a collapsed branch. With false
    * the tree stays as it is and the nearest visible ancestor is highlighted. The Sidebar uses
    * that: a tree that grows with every step down would push its other entries away.
   */
  reveal?: boolean;
  /**
    * Makes the group row selectable: selecting it calls onSelect(SHARED_NODE). Items shared as
    * single files belong to no folder, so they need a place of their own (ScopePicker). The row is
    * drawn even when no folder has been shared.
   */
  sharedFiles?: boolean;
}) {
  const data = useMemo(() => buildTreeData(folders, mounts, sharedFiles), [folders, mounts, sharedFiles]);
  const byId = useMemo(() => new Map(folders.map((f) => [f.id, f])), [folders]);
  const tree = useTree();
  // Expand once the data lands — Tree's initialize only shows up a render later
  const ready = Object.keys(tree.expandedState).length > 0;
  const didExpand = useRef(false);
  useEffect(() => {
    if (!initialExpanded || didExpand.current || !ready) return;
    didExpand.current = true;
    tree.expandAllNodes();
  });
  // A selected folder inside a collapsed branch is not visible, so expand its ancestors. Other
  // people's folders (mounts) are drawn under the "Shared with me" group: when the walk up ends
  // outside the viewer's root, expand the group.
  useEffect(() => {
    if (!reveal || !ready || !selected) return;
    let cur = byId.get(selected);
    while (cur?.parent_id && byId.has(cur.parent_id)) {
      tree.expand(cur.parent_id);
      cur = byId.get(cur.parent_id);
    }
    if (mounts && cur && !isRoot(cur)) tree.expand(SHARED_NODE);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, selected, byId]);

  // The highlight when not revealing: walking down from the top, the first collapsed ancestor
  // (nothing below it is visible).
  const shown = useMemo(() => {
    if (reveal || !selected) return selected;
    const path: string[] = [];
    let cur = byId.get(selected);
    while (cur) { path.unshift(cur.id); cur = cur.parent_id ? byId.get(cur.parent_id) : undefined; }
    for (const id of path.slice(0, -1)) if (!tree.expandedState[id]) return id;
    return selected;
  }, [reveal, selected, byId, tree.expandedState]);

  return (
    <Tree
      data={data}
      tree={tree}
      expandOnClick={false}
      levelOffset={20}
      renderNode={({ node, expanded, hasChildren, elementProps, tree: t }) => {
        if (node.value === SHARED_NODE) {
          // A group, not a folder: it only expands. No selection, checkbox or drop target.
          return (
            <div {...elementProps}
              className={[elementProps.className, "node", "node-group", sharedFiles && shown === SHARED_NODE && "selected"]
                .filter(Boolean).join(" ")}
              onClick={() => (sharedFiles ? onSelect(SHARED_NODE) : t.toggleExpanded(node.value))}>
              <span className="node-chevron" data-has-children>
                <IconChevronRight size={16} stroke={2}
                  style={{ transform: expanded ? "rotate(90deg)" : "none", transition: "transform 120ms ease" }} />
              </span>
              <IconUsers size={16} stroke={1.6} className="node-icon" />
              <span className="node-name">{node.label}</span>
            </div>
          );
        }
        const f = byId.get(node.value);
        const disabled = disabledIds?.has(node.value);
        const isSelected = shown === node.value;
        const checked = check?.isChecked(node.value) ?? false;
        // A collapsed folder hides its ticked children — the dash is what says so
        const partial = !checked && (check?.isPartial?.(node.value) ?? false);
        return (
          <div
            {...elementProps}
            className={[
              elementProps.className,
              "node",
              isSelected && "selected",
              disabled && "disabled",
            ]
              .filter(Boolean)
              .join(" ")}
            onClick={() => {
              if (!disabled) onSelect(node.value);
            }}
          >
            <span
              className="node-chevron"
              data-has-children={hasChildren || undefined}
              onClick={(e) => {
                e.stopPropagation();
                if (hasChildren) t.toggleExpanded(node.value);
              }}
            >
              {hasChildren && (
                <IconChevronRight
                  size={16}
                  stroke={2}
                  style={{
                    transform: expanded ? "rotate(90deg)" : "none",
                    transition: "transform 120ms ease",
                  }}
                />
              )}
            </span>
            {check && (
              <Checkbox
                size="xs"
                className="node-check"
                checked={checked}
                indeterminate={partial}
                // Solid ink is "all of this". The dash is a weaker claim, so
                // it gets a weaker mark — outlined, gray-7: 6.1:1 on white, well
                // clear of the 2.7:1 the covered-by-ancestor boxes dim to.
                variant={partial ? "outline" : undefined}
                color={partial ? "var(--mantine-color-gray-7)" : undefined}
                disabled={check.isDisabled(node.value)}
                aria-label={`Include ${node.label}`}
                title={partial ? "Something inside this folder is included" : undefined}
                onClick={(e) => e.stopPropagation()}
                onChange={(e) => check.onToggle(node.value, e.currentTarget.checked)}
              />
            )}
            {expanded && hasChildren ? (
              <IconFolderOpen size={16} stroke={1.6} className="node-icon" />
            ) : (
              <IconFolder size={16} stroke={1.6} className="node-icon" />
            )}
            <span className="node-name">{node.label}</span>
            {f?.synced && (
              <Badge size="xs" variant="light" color="gray" title="Structure is owned by the source — it can't be changed here">
                Synced
              </Badge>
            )}
          </div>
        );
      }}
    />
  );
}
