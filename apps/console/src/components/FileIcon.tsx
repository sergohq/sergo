import {
  IconFile, IconFileCode, IconFileSpreadsheet, IconFileText, IconFileTypeCsv, IconFileTypeDoc,
  IconFileTypeDocx, IconFileTypeHtml, IconFileTypePdf, IconFileTypePpt, IconFileTypeTxt,
  IconFileTypeXls, IconFileTypeXml, IconFileZip, IconMarkdown, IconPhoto, IconPresentation,
  type Icon,
} from "@tabler/icons-react";

/**
  * File icons by extension. Processors differ by format (PDF, office, text), so seeing the format
  * first helps explain why one file takes longer than another, and a long name may have its
  * extension cut off by the ellipsis. Only three groups have a color (PDF, office, text), muted so
  * they stand out less than status badges. Everything else is gray.
 */
type Group = "pdf" | "office" | "text" | "other";

const BY_EXT: Record<string, [Icon, Group]> = {
  pdf: [IconFileTypePdf, "pdf"],
  doc: [IconFileTypeDoc, "office"], docx: [IconFileTypeDocx, "office"], odt: [IconFileText, "office"],
  rtf: [IconFileText, "office"], hwp: [IconFileText, "office"], hwpx: [IconFileText, "office"],
  xls: [IconFileTypeXls, "office"], xlsx: [IconFileTypeXls, "office"], ods: [IconFileSpreadsheet, "office"],
  ppt: [IconFileTypePpt, "office"], pptx: [IconFileTypePpt, "office"], odp: [IconPresentation, "office"],
  key: [IconPresentation, "office"],
  txt: [IconFileTypeTxt, "text"], log: [IconFileTypeTxt, "text"],
  md: [IconMarkdown, "text"], markdown: [IconMarkdown, "text"],
  csv: [IconFileTypeCsv, "text"], tsv: [IconFileTypeCsv, "text"],
  html: [IconFileTypeHtml, "text"], htm: [IconFileTypeHtml, "text"],
  xml: [IconFileTypeXml, "text"], json: [IconFileCode, "text"], yaml: [IconFileCode, "text"],
  yml: [IconFileCode, "text"],
  png: [IconPhoto, "other"], jpg: [IconPhoto, "other"], jpeg: [IconPhoto, "other"],
  gif: [IconPhoto, "other"], webp: [IconPhoto, "other"], bmp: [IconPhoto, "other"],
  tif: [IconPhoto, "other"], tiff: [IconPhoto, "other"], svg: [IconPhoto, "other"],
  zip: [IconFileZip, "other"],
};

/** Colors are theme tokens. The gray group inherits the caller's color (className). */
const COLOR: Record<Group, string | undefined> = {
  pdf: "var(--file-pdf)", office: "var(--file-office)", text: "var(--file-text)", other: undefined,
};

export function fileIconFor(name: string): [Icon, Group] {
  const dot = name.lastIndexOf(".");
  return (dot > 0 && BY_EXT[name.slice(dot + 1).toLowerCase()]) || [IconFile, "other"];
}

export function FileIcon({ name, size = 20, stroke = 1.6, className }: {
  name: string; size?: number; stroke?: number; className?: string;
}) {
  const [I, group] = fileIconFor(name);
  const color = COLOR[group];
  return <I size={size} stroke={stroke} className={className} style={color ? { color } : undefined} />;
}
