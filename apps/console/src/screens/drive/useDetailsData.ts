import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { AgentKeyReader, Doc, Folder, List, Manager } from "../../api/types";

/**
 * What the details pane loads for what it shows: the agent keys that read the folder or the
 * document, and the document's managers. `reloadManagers` asks for the managers again, after
 * the managers dialog changed them.
 */
export function useDetailsData(selectedDoc: Doc | null, infoFolder: Folder | undefined) {
  const [folderScopes, setFolderScopes] = useState<AgentKeyReader[] | null>(null);
  useEffect(() => {
    setFolderScopes(null);
    if (!infoFolder) return;
    let live = true;
    api<List<AgentKeyReader>>(`/folders/${infoFolder.id}/agent-keys`)
      .then((r) => { if (live) setFolderScopes(r.items); })
      .catch(() => { if (live) setFolderScopes([]); });
    return () => { live = false; };
  }, [infoFolder?.id]);

  // Managers of the document: people it is shared with directly plus those inherited from the
  // folder. Reloaded after a change in the managers dialog. null means loading: starting from an
  // empty list flashed "No managers" on a slow network. A reload keeps what was shown.
  const [managersVersion, setManagersVersion] = useState(0);
  const [docManagers, setDocManagers] = useState<Manager[] | null>(null);
  useEffect(() => { setDocManagers(null); }, [selectedDoc?.id]);
  useEffect(() => {
    if (!selectedDoc) return;
    let live = true;
    api<List<Manager>>(`/documents/${selectedDoc.id}/managers`)
      .then((r) => { if (live) setDocManagers(r.items); }).catch(() => { if (live) setDocManagers([]); });
    return () => { live = false; };
  }, [selectedDoc?.id, managersVersion]);

  const [docScopes, setDocScopes] = useState<AgentKeyReader[] | "denied" | null>(null);
  useEffect(() => {
    setDocScopes(null);
    if (!selectedDoc) return;
    let live = true;
    api<List<AgentKeyReader>>(`/documents/${selectedDoc.id}/agent-keys`)
      .then((r) => { if (live) setDocScopes(r.items); })
      .catch(() => { if (live) setDocScopes("denied"); });
    return () => { live = false; };
  }, [selectedDoc?.id]);

  return { folderScopes, docManagers, docScopes, reloadManagers: () => setManagersVersion((v) => v + 1) };
}
