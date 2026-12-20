import { Anchor, Group } from "@mantine/core";
import { IconArrowUpRight } from "@tabler/icons-react";
import { useSignupPolicy } from "../lib/auth";

/** The URL of a page in the user docs. Null when the install sets no docs URL (SERGO_DOCS_URL). */
export function useDocsUrl(page = ""): string | null {
  const { docsUrl } = useSignupPolicy();
  return docsUrl ? docsUrl + page : null;
}

/**
  * A help link to the user docs. Opens in a new tab so the current screen stays. Not rendered when
  * the install has no docs URL (for example an in-house install with no outside access). `page` is
  * a page within the docs (`agent-keys/`).
 */
export function DocsLink({ page = "", children, size = "xs" }: {
  page?: string; children: React.ReactNode; size?: "xs" | "sm";
}) {
  const href = useDocsUrl(page);
  if (!href) return null;
  return (
    <Anchor href={href} target="_blank" rel="noopener" size={size} fw={500}>
      <Group gap={2} component="span" wrap="nowrap" style={{ display: "inline-flex" }}>
        {children}
        <IconArrowUpRight size={size === "xs" ? 13 : 15} stroke={1.8} />
      </Group>
    </Anchor>
  );
}

/**
 * The " · Docs" at the end of the footer line on the sign-in and sign-up screens, so a newcomer
 * can find out what Sergo is.
 */
export function DocsFoot() {
  const href = useDocsUrl();
  if (!href) return null;
  return (
    <>
      {" · "}
      <Anchor href={href} target="_blank" rel="noopener" inherit fw={500}>Docs</Anchor>
    </>
  );
}
