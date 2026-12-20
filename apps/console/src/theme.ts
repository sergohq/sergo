import {
  createTheme,
  type CSSVariablesResolver,
  type MantineColorsTuple,
} from "@mantine/core";

/**
 * Sergo Console design tokens.
 *
 * Single source of truth for color, type, and radius — styles.css consumes
 * these via CSS variables and must not define its own palette.
 *
 * Direction: ink-primary + blue accent. Solid actions are near-black; blue is
 * reserved for links, selection, focus, and active navigation, so tables stay
 * calm and the accent still reads as "this is interactive".
 */

// Near-neutral surface ramp — a whisper of cool so it doesn't go dingy next to
// the blue accent, but far less blue than Mantine's stock gray.
const gray: MantineColorsTuple = [
  "#fafafa",
  "#f4f4f6",
  "#ececef",
  "#e2e2e6",
  "#d0d0d6",
  "#a8a8b1",
  "#84848e",
  "#61616a",
  "#45454d",
  "#2a2a31",
];

// Primary. Index 6 is the button fill; 7 is Mantine's filled-hover shade.
const ink: MantineColorsTuple = [
  "#f5f5f6",
  "#e7e7e9",
  "#cbcbd0",
  "#a5a5ad",
  "#75757f",
  "#4c4e57",
  "#22242a",
  "#191b20",
  "#121317",
  "#0b0c0f",
];

// Accent. Index 6 clears WCAG AA (4.6:1) on white as link text.
const accent: MantineColorsTuple = [
  "#eef4ff",
  "#dce7ff",
  "#b8cdff",
  "#92b0fe",
  "#6e93fa",
  "#4c7bf3",
  "#2f6feb",
  "#2159c6",
  "#1a48a0",
  "#14387c",
];

export const theme = createTheme({
  // Latin and digits use Inter Tight, Hangul uses Pretendard. Pretendard's Latin is based on Inter
  // and is wide, so lists full of file names, dates and numbers fit less per line. Inter Tight is
  // the same skeleton drawn narrower (measured 2 to 4% narrower than Roboto), so it does not clash
  // with Hangul next to it.
  fontFamily:
    '"Inter Tight Variable", "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
  fontFamilyMonospace:
    '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  headings: {
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "1.375rem", lineHeight: "1.3" },
      h2: { fontSize: "1rem", lineHeight: "1.4" },
      h3: { fontSize: "0.875rem", lineHeight: "1.45" },
    },
  },
  colors: { gray, ink, accent },
  primaryColor: "ink",
  primaryShade: 6,
  defaultRadius: "md", // 8px — cards; controls drop to 6px via the resolver
  cursorType: "pointer",
});

export const cssVariablesResolver: CSSVariablesResolver = (t) => ({
  variables: {
    // Surfaces — the only names screens should reach for.
    // The page canvas: the Sidebar and the top strip sit on it, and the body is a white panel.
    "--surface-page": "#f8fafd",
    "--surface-panel": "#ffffff",
    "--surface-sunken": t.colors.gray[1],
    "--surface-border": t.colors.gray[3],
    "--control-radius": "6px",
    // Hover and selection for navigation and lists: selection is a light-blue pill, hover a faint
    // gray.
    "--nav-hover": "rgba(68, 71, 70, 0.08)",
    "--nav-hover-solid": "#eef1f5",
    "--nav-selected": "#c2e7ff",
    "--nav-selected-text": "#001d35",
    "--row-hover": "#f0f4f9",
    "--row-selected": "#c2e7ff",
    "--search-fill": "#e9eef6",
    // Notice bars above lists: a pale panel, bluish for info and yellowish for warnings. The icons
    // keep at least 3:1 contrast on the panel.
    "--notice-info-bg": "#edf2fa",
    "--notice-info-icon": t.colors.accent[6],
    "--notice-warn-bg": "#fdf3dc",
    "--notice-warn-icon": "#a35c00",
    // Three groups of file icons in muted red, blue and green, all at least 3.5:1 on white.
    "--file-pdf": "#b0605a",
    "--file-office": "#5b7fa8",
    "--file-text": "#5e8a78",
    // Maximum width of the body. The top bar is not bound by it: the frame must stay in place
    // from screen to screen, and only the body gathers into a readable column.
    "--page-max": "1120px",
    // Blocks of prose are narrowed separately. Narrowing the page alone would still let a
    // one-line subtitle span the whole page: the width a table wants and the width a sentence
    // wants are not the same.
    "--prose-max": "68ch",
  },
  light: {
    "--mantine-color-body": "#f8fafd",
    "--mantine-color-text": t.colors.ink[6],
    // Stock dimmed (gray.6) is 3.5:1 on white — below AA for the small labels
    // this console uses everywhere.
    "--mantine-color-dimmed": t.colors.gray[7],
    "--mantine-color-default-border": t.colors.gray[3],
    // Disabled controls are exempt from the contrast rules, but gray.5 on the
    // disabled fill lands at 2.0:1 — faint enough that a disabled primary
    // button reads as a rendering fault rather than as "not yet". gray.7
    // stays unmistakably inactive at ~4.7:1.
    "--mantine-color-disabled-color": "var(--mantine-color-gray-7)",
    // Stock placeholder (gray.5) is 1.9:1 on filled inputs.
    "--mantine-color-placeholder": t.colors.gray[6],
    // Blue is the accent, not the primary — links and anchors point here.
    "--mantine-color-anchor": t.colors.accent[6],
    // variant="light" label text on its own tinted background fails AA at the
    // stock .6 shades; one step down clears it without changing the fill.
    // Badge text is 10px/700 on the light tint, so it needs the 4.5:1 bar.
    // red.8 (#e03131) only reaches 3.73 there — measured, not guessed.
    "--mantine-color-red-light-color": "var(--mantine-color-red-9)",
    "--mantine-color-green-light-color": "#1b5e20",
    "--mantine-color-orange-light-color": "#8a4b06",
    "--mantine-color-accent-light-color": "var(--mantine-color-accent-8)",
  },
  dark: {},
});
