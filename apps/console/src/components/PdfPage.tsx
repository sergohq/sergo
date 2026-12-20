import { useEffect, useRef, useState } from "react";
import { Loader } from "@mantine/core";
import type { PDFDocumentLoadingTask, PDFDocumentProxy, RenderTask } from "pdfjs-dist";

/**
  * Renders a single page of the original PDF.
  *
  * The browser's built-in viewer (`<object>`) is not used because this screen is organized by page
  * number. The built-in viewer scrolls continuously: `#page=N` only positions it once on open, and
  * the slightest scroll makes the visible page differ from the page the pane says it shows, which
  * defeats showing two panes side by side. Here only that one page exists, so the two cannot
  * diverge.
  *
  * For the same reason the scale is decided here. An embedded built-in viewer tries to fit the
  * whole page, so a tall page leaves wide empty margins in a wide pane. The default is fit to
  * width: the document fills the pane and the rest scrolls down.
 */

/**
 * Fit to width, fit to page, or a fixed zoom. Percent means what it does in other viewers: 100% is
 * actual size (72 dpi points drawn at 96 dpi pixels).
 */
export type Fit = { kind: "width" } | { kind: "page" } | { kind: "zoom"; pct: number };

/** PDF points to CSS pixels. The same value as PixelsPerInch.PDF_TO_CSS_UNITS in pdf.js. */
const CSS_UNITS = 96 / 72;

type Pdfjs = typeof import("pdfjs-dist");
let pdfjsOnce: Promise<Pdfjs> | null = null;

/** pdf.js is not small and only this viewer uses it, so it loads when an original is opened. */
function loadPdfjs(): Promise<Pdfjs> {
  pdfjsOnce ??= (async () => {
    const [pdfjs, worker] = await Promise.all([
      import("pdfjs-dist"),
      import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
    ]);
    pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
    return pdfjs;
  })();
  return pdfjsOnce;
}

export function PdfPage({ url, page, fit, onScale, onPages, onFail }: {
  url: string;
  page: number;
  fit: Fit;
  /** The scale actually drawn (%), so the ± buttons in the header start from the visible size. */
  onScale: (pct: number) => void;
  onPages: (n: number) => void;
  /** A PDF that cannot be opened (encrypted, damaged). The pane then uses the built-in viewer. */
  onFail: () => void;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const pageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);

  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [box, setBox] = useState<{ w: number; h: number } | null>(null);
  const [busy, setBusy] = useState(true);

  useEffect(() => {
    let live = true;
    let task: PDFDocumentLoadingTask | null = null;
    setBusy(true);
    (async () => {
      try {
        const pdfjs = await loadPdfjs();
        task = pdfjs.getDocument({ url });
        const doc = await task.promise;
        if (!live) return;
        setPdf(doc);
        onPages(doc.numPages);
      } catch (e) {
        console.warn("pdf.js could not open the original", String((e as Error)?.message ?? e));
        // Encrypted or damaged: the pane falls back to the built-in viewer.
        if (live) { setBusy(false); onFail(); }
      }
    })();
    // Destroys the worker as well. This screen opens and closes panes often, and leftover workers
    // would pile up.
    return () => { live = false; setPdf(null); task?.destroy(); };
  }, [url]);

  // The pane height changes by dragging. With fit to width the height does not change the scale,
  // so the render effect below does not redraw while the scale stays the same.
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const read = () => setBox({ w: el.clientWidth, h: el.clientHeight });
    const ro = new ResizeObserver(read);
    ro.observe(el);
    read();
    return () => ro.disconnect();
  }, []);

  /* Do not draw the same page at the same scale twice. ResizeObserver fires repeatedly while a
     pane is dragged, and a render is not free. */
  const drawn = useRef<string>("");

  useEffect(() => {
    if (!pdf || !box || box.w === 0) return;
    let cancelled = false;
    let task: RenderTask | null = null;
    let layer: InstanceType<Pdfjs["TextLayer"]> | null = null;

    (async () => {
      const pdfjs = await loadPdfjs();
      const n = Math.max(1, Math.min(page, pdf.numPages));
      const p = await pdf.getPage(n);
      if (cancelled) return;

      const base = p.getViewport({ scale: 1 });
      const scale = fit.kind === "zoom" ? (fit.pct / 100) * CSS_UNITS
        : fit.kind === "width" ? box.w / base.width
          : Math.min(box.w / base.width, box.h / base.height);
      onScale(Math.round((scale / CSS_UNITS) * 100));

      const key = `${url}|${n}|${scale.toFixed(4)}`;
      if (drawn.current === key) return;
      setBusy(true);

      const vp = p.getViewport({ scale });
      const canvas = canvasRef.current, holder = pageRef.current, text = textRef.current;
      if (!canvas || !holder || !text) return;

      // Draw the canvas in device pixels and size it back with CSS. Otherwise the text is blurry.
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const device = p.getViewport({ scale: scale * dpr });
      canvas.width = Math.floor(device.width);
      canvas.height = Math.floor(device.height);
      canvas.style.width = `${Math.floor(vp.width)}px`;
      canvas.style.height = `${Math.floor(vp.height)}px`;
      // The text layer sits on CSS pixels and computes its size from this variable.
      holder.style.setProperty("--total-scale-factor", String(scale));

      task = p.render({ canvas, viewport: device });
      try {
        await task.promise;
      } catch {
        // Cancelled by the next render, which takes over from here.
        if (!cancelled) { setBusy(false); }
        return;
      }
      if (cancelled) return;

      // Text stays selectable: this screen is for picking sentences in the original and comparing
      // them with the chunks.
      text.replaceChildren();
      layer = new pdfjs.TextLayer({
        textContentSource: p.streamTextContent(),
        container: text,
        viewport: vp,
      });
      await layer.render().catch(() => {});
      if (cancelled) return;

      drawn.current = key;
      setBusy(false);
    })();

    return () => { cancelled = true; task?.cancel(); layer?.cancel(); };
  }, [pdf, page, fit, box?.w, box?.h, url]);

  return (
    <div className="wb-pdf" ref={boxRef}>
      <div className="wb-pdf-page" ref={pageRef}>
        <canvas ref={canvasRef} />
        <div className="wb-pdf-text" ref={textRef} />
      </div>
      {busy && <div className="wb-pdf-busy"><Loader size="sm" /></div>}
    </div>
  );
}
