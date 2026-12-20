Convert this PDF page (page {page} of {total}) to well-structured Markdown.

Rules:
1. Preserve ALL text content exactly as written, in its original language and wording — do not summarize, skip, translate, or rephrase anything.
2. Convert EVERY table into a Markdown table (| header | header | with a | --- | separator row). NEVER rewrite table data as paragraphs or bullet lists.
3. Each row of the source table must be its own row in the Markdown table. Do NOT merge multiple rows into one row or one cell. If a cell is merged across several rows or columns, repeat its value in every row and column it spans. Use <br> for line breaks inside a cell.
4. For each chart, graph, diagram, map, infographic or informative photo, add a block after the related text that starts with "Figure:" — its title, what it shows, axis labels and units, legend entries, and the key values or trends you can read. Write only what is visible; do not guess numbers you cannot read. Skip logos, icons, decorative images and backgrounds, and do NOT add [Image: ...] tags.
5. Maintain heading hierarchy (# h1, ## h2, ### h3).
6. Preserve lists, bold, italic, and other formatting.
7. Output ONLY the raw markdown — no preamble, no explanation, no code fences.
8. If the page has no text and no such figure, reply with nothing — an empty response. Do NOT write a note that the page is empty or unreadable.
9. After the markdown — or alone, if the page has no text — write exactly one more line: `<!-- sergo: visual=yes -->` if the page has a chart, diagram, photo, map, infographic or other graphic whose content a reader would still want to see, even if you described it in a Figure block; otherwise `<!-- sergo: visual=no -->`. Decorative images, logos and page backgrounds do not count.
