/** "3 documents", "1 folder", "2 documents and 1 folder". Shared by confirm dialogs and trash. */
export function countText(docs: number, folders: number): string {
  const parts = [];
  if (docs) parts.push(`${docs} ${docs === 1 ? "document" : "documents"}`);
  if (folders) parts.push(`${folders} ${folders === 1 ? "folder" : "folders"}`);
  return parts.join(" and ");
}

/**
 * What Cancel processing promises: this run never happened (an earlier result, if any, stays),
 * and pages the model already read are charged because they did cost money. Keeping the pages
 * read would create a "partly searchable document" state and more rules.
 */
export const CANCEL_NOTE =
  "It stops now and keeps nothing from this run — a file processed before keeps its earlier result. "
  + "Pages a language model already read are still charged.";

/** What is in the trash. A folder deleted whole counts as one folder. */
export function trashCountText(items: { kind?: "document" | "folder" }[]): string {
  const folders = items.filter((t) => t.kind === "folder").length;
  return countText(items.length - folders, folders);
}
