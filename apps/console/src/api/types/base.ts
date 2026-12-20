/** The small shapes every part of the API uses. */

/** A reference to another resource. `name` is null when it has been deleted. */
export interface Ref {
  id: string;
  name: string | null;
}

/** A reference to a person. Sent as a username alone, received as this pair. */
export interface PersonRef {
  username: string;
  name: string;
}

/**
 * none: no job (not processed). queued: approved and waiting to start. running: under way.
 * The last two both count as busy (isBusy).
 */
export type ProcessingStatus = "none" | "queued" | "running" | "done" | "failed";

/** The envelope of list responses. */
export interface List<T> {
  items: T[];
}
