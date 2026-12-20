/** Notices: what everyone sees, and what an admin edits. */

import type { PersonRef } from "./base";

/**
 * The kind of a notice and where it shows: popup is the dialog after sign-in, banner the
 * bar above the document list.
 */
export type NoticeKind = "info" | "warning";

export type NoticePlacement = "popup" | "banner" | "both";

/**
 * A notice to show the current user now (GET /me/notices): written by an admin, or a system
 * notice. Read and dismissed marks are kept in the browser.
 */
export interface Notice {
  /** A system notice id names its stage (storage-90, storage-full, credits-negative). */
  id: string;
  kind: NoticeKind;
  title: string;
  body: string;
  placement: NoticePlacement;
  link_url: string | null;
  link_label: string | null;
  /** false: the banner cannot be dismissed (the user is blocked until it is resolved). */
  dismissible: boolean;
  /** Null when it comes from Sergo itself. */
  created_by: PersonRef | null;
  starts_at: string | null;
}

/** One row of Admin › Notices, including ended and not yet started notices. */
export interface AdminNotice {
  id: string;
  kind: NoticeKind;
  title: string;
  body: string;
  placement: NoticePlacement;
  audience: "all" | "admins";
  link_url: string | null;
  link_label: string | null;
  starts_at: string;
  /** Null: until it is deleted. */
  ends_at: string | null;
  created_by: PersonRef | null;
  created_at: string;
}
