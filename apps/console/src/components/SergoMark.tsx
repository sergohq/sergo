import markUrl from "../assets/mark.svg";
import lockupUrl from "../assets/lockup.svg";

/**
 * The Sergo mark — six books on two shelves, on a tile shading from sky blue to royal blue. Kept
 * small so it sits with the sidebar's 18px icons rather than above them.
 *
 * public/favicon.svg is the same drawing; the tile carries its colour, so it serves dark tabs too.
 */
export function SergoMark({ size = 32 }: { size?: number }) {
  return (
    <img
      src={markUrl}
      width={size}
      height={size}
      alt=""
      draggable={false}
      style={{ display: "block", flex: "none" }}
    />
  );
}

// lockup.svg is 3455 x 1031.5 in its own units, where 1000 is one em of the word.
const LOCKUP_RATIO = 3455 / 1031.5;

/**
 * Mark and lowercase "sergo" together, as on the public site. The word is drawn from Instrument
 * Sans 500 outlines at 90% width, so it needs no web font. `size` is the word's
 * font size in px; the picture is about that tall.
 */
export function SergoLockup({ size = 22 }: { size?: number }) {
  const height = (size * 1031.5) / 1000;
  return (
    <img
      src={lockupUrl}
      height={height}
      width={height * LOCKUP_RATIO}
      alt="sergo"
      draggable={false}
      style={{ display: "block", flex: "none" }}
    />
  );
}
