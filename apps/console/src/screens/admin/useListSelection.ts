import { useSearchParams } from "react-router-dom";

/**
 * The view and the selected row of a list screen. Both live in the URL (?view=, ?select=), so
 * a reload or a link lands on the same row. Changing the view clears the selection (the id
 * belongs to another list).
 *
 * param is the name of the view parameter (usually view; preset on the presets screen).
 * fallback is the first view, which is not written to the URL; without it the view is always
 * written. How to read the view value (and what an unknown value becomes) is up to the screen.
 */
export function useListSelection<V extends string = string>(param: string, fallback?: V) {
  const [params, setParams] = useSearchParams();

  const nav = (next: { view?: V; select?: string | null }) => {
    const p = new URLSearchParams(params);
    if (next.view !== undefined) {
      if (next.view === fallback) p.delete(param); else p.set(param, next.view);
      p.delete("select");
    }
    if (next.select !== undefined) {
      if (next.select) p.set("select", next.select); else p.delete("select");
    }
    setParams(p, { replace: true });
  };
  const pick = (id: string | null) => nav({ select: id });

  /** A click on empty list space clears the selection. Clicks on rows, buttons, links and inputs
   *  do not. */
  const clearOnEmpty = (e: React.MouseEvent) => {
    if (!(e.target as HTMLElement).closest("tr.drive-row, button, a, input")) pick(null);
  };

  return { view: params.get(param), selected: params.get("select"), nav, pick, clearOnEmpty };
}
