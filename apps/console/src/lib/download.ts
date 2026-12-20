import { downloadOriginal } from "../api/client";
import { toast } from "./toast";

/**
 * Saves a document's original as a file, and says so when that fails. The original is always
 * kept. The request needs the token, so it is fetched and saved, not opened as a link.
 */
export async function saveOriginal(doc: { id: string; name: string }): Promise<void> {
  try {
    await downloadOriginal(doc);
  } catch {
    toast("Couldn't download the original.");
  }
}
