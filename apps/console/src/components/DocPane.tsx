import { useEffect, useRef, useState } from "react";
import {
  ActionIcon, Badge, Button, Group, Loader, Menu, Pagination, Stack, Text, Tooltip,
} from "@mantine/core";
import {
  IconCheck, IconChevronDown, IconDownload, IconEyeOff, IconFile, IconMinus, IconPlus,
} from "@tabler/icons-react";
import { PdfPage, type Fit } from "./PdfPage";
import { V1, api, bearer } from "../api/client";
import { messageFor } from "../lib/messages";
import { extOf } from "../lib/format";
import { toast } from "../lib/toast";
import type { Chunks, Doc, Feedback, List, Rendition } from "../api/types";
import { busyText, isBusy } from "../lib/status";
import { saveOriginal } from "../lib/download";
import { HowMade } from "./DocHistory";
import { MissedFor, missExcerpt } from "./MissedFor";

/**
  * The original and the chunks side by side. Each of the two panes can show either one.
  *
  * A document has one set of chunks (reprocessing overwrites it), so a pane has only those two
  * choices, and what the document was processed with is told by the details pane and the
  * processing history, not by the pane head. One page number moving both panes is what makes the
  * comparison work. The panes take all the remaining height of the body.
 */
export type View = "original" | "chunks";

/**
  * The formats a pane shows directly, and the type each is shown as. The type is picked by
  * extension and the downloaded file is rewrapped in it: the Content-Type from the server or the
  * uploader is not trusted. A blob has the console's origin, so showing a format that can carry
  * scripts (html, svg) would let that script reach the sign-in token. Those are download only
  * (DOWNLOAD_ONLY). Everything else (office files and so on) is shown as its PDF rendition.
 */
const TEXT = "text/plain; charset=utf-8";

const PREVIEW = new Map([
  ["pdf", "application/pdf"], ["txt", TEXT], ["md", TEXT], ["csv", TEXT], ["json", TEXT],
  ["png", "image/png"], ["jpg", "image/jpeg"], ["jpeg", "image/jpeg"], ["gif", "image/gif"], ["webp", "image/webp"],
]);

const DOWNLOAD_ONLY = new Set(["html", "htm", "xhtml", "svg", "xml"]);

const needsCopy = (name: string) => !PREVIEW.has(extOf(name)) && !DOWNLOAD_ONLY.has(extOf(name));

// A text original is drawn up to this many characters. Beyond that only the start is shown, so
// the pane does not freeze.
const TEXT_LIMIT = 1_000_000;

/**
 * Decodes a text file. If it is not UTF-8, tries euc-kr (the cp949 that Notepad on Korean Windows
 * writes).
 */
function decodeText(buf: ArrayBuffer): string {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    return new TextDecoder("euc-kr").decode(buf);
  }
}

export function Pane({ side, view, onView, doc, pages, page, onPage, loaded, onLoad, onUnload, onPages, onChunkPages,
  onHistory, footEnd }: {
  side: "left" | "right";
  onHistory?: () => void;
  /** The right end of the foot row. The left pane puts the sync toggle there. */
  footEnd?: React.ReactNode;
  view: View;
  onView: (v: View) => void;
  doc: Doc;
  pages: number;
  page: number;
  onPage: (p: number) => void;
  loaded: boolean;
  onLoad: () => void;
  onUnload: () => void;
  onPages: (n: number) => void;
  onChunkPages: (n: number) => void;
}) {
  const original = view === "original";
  const [chunks, setChunks] = useState<Chunks | null>(null);
  // A failed load must not leave the pane silently empty: show the reason and "Try again", as
  // other screens do.
  const [chunksError, setChunksError] = useState<string | null>(null);
  const [chunksTry, setChunksTry] = useState(0);
  // Passages (excerpts) this user gave a 👎 before, so they show "Recorded" on a later visit.
  const [missed, setMissed] = useState<Set<string>>(new Set());
  const [originalUrl, setOriginalUrl] = useState<string | null>(null);
  const [originalError, setOriginalError] = useState(false);
  const [originalText, setOriginalText] = useState<string | null>(null);
  const [isPdf, setIsPdf] = useState(false);
  const [native, setNative] = useState(false);

  useEffect(() => {
    if (original) { setChunks(null); return; }
    let live = true;
    setChunksError(null);
    api<Chunks>(`/documents/${doc.id}/chunks?page=${page}`)
      .then((c) => { if (live) { setChunks(c); onChunkPages(c.page_count); } })
      .catch((e) => { if (live) { setChunks(null); setChunksError(messageFor(e)); } });
    return () => { live = false; };
  }, [doc.id, doc.chunk_count, original, page, chunksTry]);

  useEffect(() => {
    if (original) return;
    let live = true;
    api<List<Feedback>>(`/me/feedback?document_id=${doc.id}`)
      .then((f) => { if (live) setMissed(new Set(f.items.filter((x) => x.verdict === "down").map((x) => x.excerpt ?? ""))); })
      .catch(() => {});
    return () => { live = false; };
  }, [doc.id, original]);

  /* An original the browser cannot show (office files) is replaced by the PDF rendition the server
     makes. While it is being made, ask again every 2 seconds. */
  const usesCopy = needsCopy(doc.name);
  const downloadOnly = DOWNLOAD_ONLY.has(extOf(doc.name));
  const shownType = usesCopy ? "application/pdf" : PREVIEW.get(extOf(doc.name)) ?? "application/octet-stream";
  const [copy, setCopy] = useState<Rendition | null>(null);
  const [attempt, setAttempt] = useState(0);
  // Processing may have queued the conversion at low priority (Basic on a docx). When a person
  // is waiting for it, move it to the front, once per document.
  const hurried = useRef<string | null>(null);
  useEffect(() => {
    if (!original || !loaded || downloadOnly) return;
    let url: string | null = null;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const auth = { headers: bearer() };
    async function run() {
      try {
        if (usesCopy) {
          let r = await api<Rendition>(`/documents/${doc.id}/renditions/pdf`);
          if (r.status === "queued" && hurried.current !== doc.id) {
            hurried.current = doc.id;  // POST sets the priority of a queued job to 0
            r = await api<Rendition>(`/documents/${doc.id}/renditions/pdf`, { method: "POST" }).catch(() => r);
          }
          if (!live) return;
          setCopy(r);
          if (r.status === "queued" || r.status === "running") { timer = setTimeout(run, 2000); return; }
          if (r.status !== "done") return;
        }
        const res = await fetch(`${V1}/documents/${doc.id}/${usesCopy ? "renditions/pdf/file" : "original"}`, auth);
        if (!res.ok) throw new Error("unreachable");
        // Use the type picked by extension, not the one received, so that a .pdf uploaded as
        // text/html is not rendered as html.
        const b = new Blob([await res.arrayBuffer()], { type: shownType });
        const pdf = (await b.slice(0, 5).text()) === "%PDF-";
        const text = shownType === TEXT && !pdf ? decodeText(await b.arrayBuffer()) : null;
        if (!live) return;
        url = URL.createObjectURL(b);
        setOriginalText(text);
        setIsPdf(pdf);
        setNative(false);
        setOriginalUrl(url);
      } catch {
        if (live) { setOriginalUrl(null); setOriginalError(true); }
      }
    }
    setOriginalUrl(null);
    setOriginalError(false);
    void run();
    return () => { live = false; clearTimeout(timer); if (url) URL.revokeObjectURL(url); };
  }, [doc.id, original, loaded, usesCopy, downloadOnly, shownType, attempt]);

  async function makeCopy() {
    try {
      setCopy(await api<Rendition>(`/documents/${doc.id}/renditions/pdf`, { method: "POST" }));
      setAttempt((a) => a + 1);
    } catch (e) { toast(messageFor(e)); }
  }

  const [fit, setFit] = useState<Fit>({ kind: "width" });
  const [shown, setShown] = useState(100);
  const zoomTo = (pct: number) => setFit({ kind: "zoom", pct: Math.min(400, Math.max(25, Math.round(pct))) });
  const ours = isPdf && !native;
  const fragment = `#page=${page}&view=FitH`;

  return (
    <section className="wb-pane" aria-label={`${side} pane`}>
      <div className="wb-pane-head">
        <Group justify="space-between" gap="xs" wrap="nowrap">
          <Group gap={8} wrap="nowrap">
            {/* The view rarely changes, so it is a menu instead of a segmented switch: less
                weight in the pane head. */}
            <Menu position="bottom-start" width={160} shadow="md">
              <Menu.Target>
                <Button size="compact-xs" variant="default" radius="xl" aria-label={`${side} pane shows`}
                  rightSection={<IconChevronDown size={12} stroke={2} />}>
                  {original ? "Original" : "Chunks"}
                </Button>
              </Menu.Target>
              <Menu.Dropdown>
                {(["original", "chunks"] as const).map((v) => (
                  <Menu.Item key={v} onClick={() => onView(v)}
                    rightSection={v === view ? <IconCheck size={13} stroke={2.2} /> : null}>
                    {v === "original" ? "Original" : "Chunks"}
                  </Menu.Item>
                ))}
              </Menu.Dropdown>
            </Menu>
            {/* Says that this pane shows a PDF copy, not the original itself, and which of the two
                processing read. */}
            {original && usesCopy && copy?.status === "done" && (
              <Tooltip withArrow multiline maw={300}
                label={`Browsers can't show .${extOf(doc.name)} — this is the PDF made from it. ${
                  doc.processing.rendition_format === "pdf" ? "Processing read this copy, so chunk pages match its pages."
                  : doc.processing.status !== "done" ? ""
                  : doc.pages_estimated ? `Processing read the original .${extOf(doc.name)}, and its chunk pages are still estimates — they may not line up with this copy.`
                  : `Processing read the original .${extOf(doc.name)}; its chunk pages were matched to this copy.`}`}>
                <Badge size="sm" variant="light" color="gray">PDF copy</Badge>
              </Tooltip>
            )}
            {/* Whether search uses the chunks is told by the status badge in the page header. This
                tells what made them. */}
            {!original && doc.processing.status === "done" && doc.chunk_count > 0 && <HowMade doc={doc} onHistory={onHistory} />}
            {!original && chunks?.pages_estimated && (
              // txt and md get no PDF copy, so their pages stay estimates. Do not say they will
              // change.
              <Tooltip withArrow multiline maw={300}
                label={"This file has no pages of its own, so these page numbers are estimates."
                  + (usesCopy ? " They change to the pages of its PDF copy once that is made." : "")}>
                <Badge size="sm" variant="light" color="gray">≈ pages</Badge>
              </Tooltip>
            )}
          </Group>

          <Group gap={6} wrap="nowrap">
            {original && loaded && (
              <>
                {ours && (
                  <Button.Group>
                    <Button size="compact-xs" variant="default" aria-label="Zoom out" onClick={() => zoomTo(shown - 15)}>
                      <IconMinus size={12} stroke={2} />
                    </Button>
                    <Tooltip withArrow label={fit.kind === "width"
                      ? "Filling the pane's width — click to fit the whole page"
                      : fit.kind === "page" ? "The whole page fits — click to fill the width"
                        : "Click to fill the pane's width"}>
                      <Button size="compact-xs" variant="default" style={{ minWidth: 58 }}
                        onClick={() => setFit(fit.kind === "page" ? { kind: "width" } : { kind: "page" })}>
                        <Text size="xs" fw={fit.kind === "zoom" ? 400 : 600}>
                          {fit.kind === "zoom" ? `${fit.pct}%` : fit.kind === "width" ? "Width" : "Page"}
                        </Text>
                      </Button>
                    </Tooltip>
                    <Button size="compact-xs" variant="default" aria-label="Zoom in" onClick={() => zoomTo(shown + 15)}>
                      <IconPlus size={12} stroke={2} />
                    </Button>
                  </Button.Group>
                )}
                {originalUrl && !usesCopy && (
                  <Tooltip label="Download the original" withArrow>
                    <ActionIcon variant="subtle" color="gray" radius="xl" component="a" href={originalUrl}
                      download={doc.name} aria-label="Download the original">
                      <IconDownload size={16} stroke={1.7} />
                    </ActionIcon>
                  </Tooltip>
                )}
                {/* A pane showing the copy lets the user choose which file to download. The
                    original comes first: it is the file Download gives elsewhere. */}
                {originalUrl && usesCopy && (
                  <Menu position="bottom-end" width={220} shadow="md">
                    <Menu.Target>
                      <Tooltip label="Download" withArrow>
                        <ActionIcon variant="subtle" color="gray" radius="xl" aria-label="Download">
                          <IconDownload size={16} stroke={1.7} />
                        </ActionIcon>
                      </Tooltip>
                    </Menu.Target>
                    <Menu.Dropdown>
                      <Menu.Item onClick={() => saveOriginal(doc)}>Original (.{extOf(doc.name)})</Menu.Item>
                      <Menu.Item component="a" href={originalUrl}
                        download={`${doc.name.replace(/\.[^.]+$/, "")}.pdf`}>PDF copy</Menu.Item>
                    </Menu.Dropdown>
                  </Menu>
                )}
                <Tooltip label="Unload the original" withArrow>
                  <ActionIcon variant="subtle" color="gray" radius="xl" aria-label="Unload the original"
                    onClick={onUnload}>
                    <IconEyeOff size={16} stroke={1.7} />
                  </ActionIcon>
                </Tooltip>
              </>
            )}
          </Group>
        </Group>
      </div>

      <div className="wb-pane-body" data-original={original && loaded ? "true" : undefined}>
        {original && !loaded && (
          <div className="wb-empty">
            <IconFile size={30} stroke={1.4} style={{ color: "var(--mantine-color-dimmed)" }} />
            <Text size="sm" fw={600}>{doc.name}</Text>
            <Button size="xs" variant="default" onClick={onLoad}>Load original</Button>
            <Text size="xs" c="dimmed" maw={280}>Not loaded yet — this downloads the whole file.</Text>
          </div>
        )}
        {original && loaded && !originalUrl && usesCopy && copy && copy.status !== "done" && (
          <div className="wb-empty">
            {copy.status === "queued" || copy.status === "running" ? (
              <><Loader size="sm" /><Text size="xs" c="dimmed">Making a PDF copy…</Text></>
            ) : (
              <>
                <IconFile size={30} stroke={1.4} style={{ color: "var(--mantine-color-dimmed)" }} />
                <Text size="sm" c="dimmed" maw={320}>
                  {copy.status === "failed" ? copy.reason
                    : `Browsers can't show .${extOf(doc.name)} files. Make a PDF copy to look at it next to the chunks.`}
                </Text>
                {/* A failed copy can be requested again: the converter may have crashed or been
                    fixed since, and a docx has no other way to be shown. */}
                <Button size="xs" variant="default" onClick={makeCopy}>
                  {copy.status === "failed" ? "Try again" : "Make a PDF copy"}
                </Button>
              </>
            )}
          </div>
        )}
        {original && loaded && !originalUrl && originalError && (
          <div className="wb-empty">
            <Text size="sm" fw={600}>Couldn't load the original</Text>
            <Text size="xs" c="dimmed">Check the connection and try again.</Text>
            <Button size="xs" variant="default" onClick={() => setAttempt((a) => a + 1)}>Try again</Button>
          </div>
        )}
        {original && loaded && downloadOnly && (
          <div className="wb-empty">
            <IconFile size={30} stroke={1.4} style={{ color: "var(--mantine-color-dimmed)" }} />
            <Text size="sm" c="dimmed" maw={320}>
              .{extOf(doc.name)} files aren't shown here — they can run code in the page. Download it to open it.
            </Text>
            <Button size="xs" variant="default" onClick={() => saveOriginal(doc)}>Download the original</Button>
          </div>
        )}
        {original && loaded && !downloadOnly && !originalUrl && !originalError && (!usesCopy || !copy || copy.status === "done") && (
          <div className="wb-empty"><Loader size="sm" /><Text size="xs" c="dimmed">Loading the original…</Text></div>
        )}
        {original && loaded && originalUrl && ours && (
          <PdfPage url={originalUrl} page={page} fit={fit} onScale={setShown} onPages={onPages} onFail={() => setNative(true)} />
        )}
        {/* Only a PDF that pdf.js could not open goes to the browser's viewer. The type is fixed
            to pdf so it cannot be rendered as anything else. */}
        {original && loaded && originalUrl && isPdf && native && (
          <object key={fragment} className="wb-page" data={`${originalUrl}${fragment}`} type="application/pdf">
            <Text size="sm" c="dimmed">This browser can't preview this file — download it instead.</Text>
          </object>
        )}
        {original && loaded && originalUrl && !isPdf && originalText !== null && (
          <>
            {originalText.length > TEXT_LIMIT && (
              <Text size="xs" c="dimmed" px={16} pt={10}>Showing the start of the file — download it for the rest.</Text>
            )}
            <pre className="wb-text">{originalText.slice(0, TEXT_LIMIT)}</pre>
          </>
        )}
        {original && loaded && originalUrl && !isPdf && shownType.startsWith("image/") && (
          <img className="wb-image" src={originalUrl} alt={doc.name} />
        )}
        {original && loaded && originalUrl && !isPdf && shownType === "application/pdf" && (
          <div className="wb-empty">
            <Text size="sm" c="dimmed" maw={320}>This file doesn't open as a PDF — download it instead.</Text>
          </div>
        )}

        {!original && (
          <Stack gap={8}>
            {chunksError && (
              <div className="wb-empty">
                <Text size="sm" fw={600}>Couldn't load the chunks</Text>
                <Text size="xs" c="dimmed">{chunksError}</Text>
                <Button size="xs" variant="default" onClick={() => setChunksTry((t) => t + 1)}>Try again</Button>
              </div>
            )}
            {chunks && chunks.chunk_count === 0 && (
              <div className="wb-empty">
                <Text size="sm" c="dimmed">
                  {isBusy(doc.processing)
                    ? `${busyText(doc).replace(/\.$/, "")}. Chunks appear when it's done.`
                    : doc.processing.status === "failed" ? "No chunks — processing failed."
                    : doc.processing.status === "none" ? "No chunks — this document hasn't been processed."
                    : "No chunks."}
                </Text>
              </div>
            )}
            {chunks && chunks.chunk_count > 0 && chunks.items.length === 0 && (
              <Text size="sm" c="dimmed">No chunks start on this page.</Text>
            )}
            {chunks?.items.map((c, i) => (
              <div key={c.seq} className="wb-chunk">
                <Group gap={8} wrap="nowrap">
                  <Text size="xs" fw={600} c="dimmed">#{chunks.offset + i + 1}</Text>
                  {c.heading && <Text size="xs" fw={600} truncate title={c.heading}>§ {c.heading}</Text>}
                  <Text size="xs" c="dimmed" style={{ flex: 1, whiteSpace: "nowrap" }}>{c.char_count} chars</Text>
                  <MissedFor doc={doc} chunk={c} recorded={missed.has(missExcerpt(c))} />
                </Group>
                <pre className="wb-chunk-text">{c.text}</pre>
              </div>
            ))}
          </Stack>
        )}
      </div>

      <div className="wb-pane-foot">
        <Pagination size="xs" total={pages} value={Math.min(page, pages)} onChange={onPage}
          siblings={1} boundaries={1} withEdges />
        {footEnd && <div className="wb-pane-foot-end">{footEnd}</div>}
      </div>
    </section>
  );
}
