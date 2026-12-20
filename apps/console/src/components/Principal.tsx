/**
 * Who someone is, on one line: username first, display name after it.
 *
 * Names collide and usernames don't, and the question a sharing screen asks is
 * "which of these people is it?" — so the unique handle leads and the human
 * name trails as a hint. A fresh signup has no separate name (the server sets
 * it to the username), and a group has none at all; in both cases the line is
 * just the handle rather than the same word twice.
 */
import { Text } from "@mantine/core";
import type { PersonRef } from "../api/types";

/**
 * Mantine's own initials take the first two characters of a single-word name,
 * which turns "관리자" into "관리" — a second, wrong-looking copy of the name
 * sitting right next to the real one. One character per word, at most two.
 */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  const picked = words.length === 1 ? [words[0]] : [words[0], words[words.length - 1]];
  return picked.map((w) => [...w][0]).join("").toUpperCase();
}

/** The trailing name, or null when there is nothing to add. */
export function principalName(p: PersonRef): string | null {
  const name = p.name?.trim();
  return name && name !== p.username ? name : null;
}

/** Several people in a sentence — "Ava Bennett and Noah Carter", "A, B and C". */
export function peopleText(names: string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** One-line form for dense cells — "ava-hr (Ava Bennett)". */
export function principalText(p: PersonRef): string {
  const name = principalName(p);
  return name ? `${p.username} (${name})` : p.username;
}

export function Principal({
  p,
  size = "sm",
  fw,
}: {
  p: PersonRef;
  size?: string;
  fw?: number;
}) {
  const name = principalName(p);
  return (
    <>
      <Text span size={size} fw={fw} className="mono" truncate>
        {p.username}
      </Text>
      {name && (
        <Text span size="xs" c="dimmed" truncate>
          {name}
        </Text>
      )}
    </>
  );
}
