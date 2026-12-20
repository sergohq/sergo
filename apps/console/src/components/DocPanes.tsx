import { useEffect, useRef, useState } from "react";
import { ActionIcon, Tooltip } from "@mantine/core";
import { IconLink, IconLinkOff } from "@tabler/icons-react";
import type { Doc, ProcessOptions } from "../api/types";
import { Pane, type View } from "./DocPane";
import "./runpanes.css";

export function DocPanes({ doc, options, initialPage = 1, onPageShown, onHistory }: {
  doc: Doc;
  options: ProcessOptions | null;
  /** Opens the processing history. Called from "How these chunks were made" in the chunks pane. */
  onHistory?: () => void;
  /** When opened from a search result: the page of that passage. */
  initialPage?: number;
  /**
   * Called when the shown page changes. The screen writes it to the URL (?page=) so that a reload
   * or a link opens the same page.
   */
  onPageShown?: (p: number) => void;
}) {
  const [left, setLeft] = useState<View>("original");
  const [right, setRight] = useState<View>("chunks");
  const [loaded, setLoaded] = useState(false);
  const [leftPage, setLeftPage] = useState(initialPage);
  const [rightPage, setRightPage] = useState(initialPage);
  const [sync, setSync] = useState(true);
  // Ignore a page that comes back from the URL after this component wrote it. Otherwise a page
  // turned in one pane with sync off would be applied to both panes again.
  const wrote = useRef<string | null>(null);
  useEffect(() => {
    if (`${doc.id}:${initialPage}` === wrote.current) return;
    setLeftPage(initialPage);
    setRightPage(initialPage);
  }, [doc.id, initialPage]);

  // The page count comes from the opened PDF; before it is opened, from the count the server
  // measured; failing that, from the chunks.
  const [pdfPages, setPdfPages] = useState<number | null>(null);
  const [chunkPages, setChunkPages] = useState<number | null>(null);
  const pages = pdfPages ?? doc.page_count ?? chunkPages ?? 1;
  useEffect(() => { setPdfPages(null); setChunkPages(null); }, [doc.id]);

  const autoOpen = options ? !options.original_on_demand : false;
  useEffect(() => { setLoaded(autoOpen); }, [doc.id, autoOpen]);
  const goPage = (side: "left" | "right") => (p: number) => {
    if (sync) { setLeftPage(p); setRightPage(p); }
    else if (side === "left") setLeftPage(p);
    else setRightPage(p);
    wrote.current = `${doc.id}:${p}`;
    onPageShown?.(p);
  };

  const shared = {
    doc, pages, loaded, onHistory,
    onLoad: () => setLoaded(true), onUnload: () => setLoaded(false),
    onPages: setPdfPages, onChunkPages: setChunkPages,
  };

  return (
    <div className="wb">
      <div className="wb-panes">
        {/* Turning pages together is almost always on, so it gets no row of its own. The toggle
            sits where pages are turned: at the foot of the left pane, between the two panes. */}
        <Pane side="left" view={left} onView={setLeft} page={leftPage} onPage={goPage("left")} {...shared}
          footEnd={(
            <Tooltip withArrow label={sync ? "Pages turn together — click to turn each pane on its own"
              : "Each pane turns on its own — click to turn pages together"}>
              <ActionIcon variant={sync ? "subtle" : "light"} color={sync ? "gray" : "orange"} radius="xl"
                size="sm" aria-label="Turn pages together" aria-pressed={sync}
                onClick={() => { if (!sync) setLeftPage(rightPage); setSync(!sync); }}>
                {sync ? <IconLink size={14} stroke={1.8} /> : <IconLinkOff size={14} stroke={1.8} />}
              </ActionIcon>
            </Tooltip>
          )} />
        <Pane side="right" view={right} onView={setRight} page={rightPage} onPage={goPage("right")} {...shared} />
      </div>
    </div>
  );
}

/* ── Processing history ─────────────────────────────────────────────────── */
