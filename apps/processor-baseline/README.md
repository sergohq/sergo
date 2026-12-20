# Baseline image

Four parsers and one processor that uses a model. Compose runs this image as two services, one per
pool: `baseline-cpu` (`serve --pool cpu`) and `baseline-io` (`serve --pool io`). The code that
reads each format is here, and so are the pool settings (`processor_baseline/main.py`). The
contract (`Host`, `JobHandle`), the loop (`serving`) and the steps of one job (`job.run`) come
from [sergo-processor](../../packages/processor/README.md).

| Processor | Reads | Model | Pool | Code |
|---|---|---|---|---|
| `read-pdf.pypdfium2` | pdf | no | cpu (2 slots) | `processor_baseline/read_pdf.py` |
| `read-docx.python-docx` | docx | no | cpu (2 slots) | `processor_baseline/read_docx/` |
| `read-pptx.python-pptx` | pptx | no | cpu (2 slots) | `processor_baseline/read_pptx/` |
| `read-text.plain` | txt, md | no | cpu (2 slots) | `processor_baseline/read_text.py` |
| `transcribe-page.llm` | pdf | yes | io (16 slots) | `processor_baseline/llm/transcribe_page.py` |

- A processor id is `task.method`, so it does not contain the image name (baseline). Which image
  a processor is packaged in is a deployment decision. Modules and classes are named after the
  task: `read-pdf` is `read_pdf.ReadPdf`.
- Pools and slots are set in `pools()` in `main.py`. The command line and the loop are
  `sergo_processor.serving.main`:
  - `python -m processor_baseline.main serve` serves every pool. `--pool cpu` or `--pool io`
    serves that pool only.
  - `python -m processor_baseline.main announce` writes the processors to the registry, prints
    each announcement as a JSON line and exits. Use it to check the options schemas.
- Why the pools are separate, and how to scale them, is in the package's
  [internals](../../packages/processor/docs/internals.md), sections "The loop and wakeups" and
  "Sync work and CPU: threads, and replicas to scale". In short: the parsers share one core
  however many slots they have, so add replicas of `baseline-cpu`. Model calls mostly wait, so
  `baseline-io` scales with slots.
- `CONNECTIONS` in `main.py` is the number of DB connections each pool needs (cpu 2, io 3). The
  cap of a process is the sum over the pools it serves, plus one for polling: 3 for
  `baseline-cpu`, 4 for `baseline-io`, 6 with both pools. `SERGO_PROCESSOR_DB_POOL` overrides it.
- Sync work (text extraction, page pictures) runs off the event loop with `asyncio.to_thread`.
  The loop stays free to extend the lease and send the heartbeat.
- PDFs are opened only through `sergo_processor.pdf`, which the API uses too. PDFium is not
  thread-safe, even across different documents, so that module puts every call behind one lock
  and lets no PDFium object out. Test PDFs are made with reportlab, a dev dependency that is not
  in the image.
- `processor_baseline/ooxml.py` holds what the docx and pptx readers share: the message for a
  file that does not open, telling a library's exception from a bug in this code, and writing a
  table as Markdown.

An office file reaches `read-pdf.pypdfium2` or `transcribe-page.llm` as the PDF rendition made by
the [libreoffice image](../processor-libreoffice/README.md), when the preset rule says
`read_as = pdf`. In the Basic preset, docx and pptx are read from the original. The preset rules
decide which processor reads a format. This image only announces what it can do and its defaults.

## Options every processor takes

All five cut their text with `split_pages`, so they share its options (`SplitOptions` in
`sergo_processor.split`). A preset rule can override them.

| Option | Default | |
|---|---|---|
| `splitter` | `page` | `page`: a page is one chunk, and only a page over the token cap is split, at a heading, blank line, table row or sentence end. `window`: fixed-size character windows |
| `chunk_tokens` | 512 | Max tokens per chunk, for `page` (64 to 8000) |
| `chunk_size` | 1200 | Max characters per chunk, for `window` |
| `overlap` | 100 | Characters shared by neighbouring chunks, for `window` |

A chunk never crosses a page. For docx, a section counts as a page.

## read-pdf.pypdfium2

- Reads the text layer as it is, through PDFium (pypdfium2). There is no OCR. `\r\n` line breaks
  become `\n`.
- A PDF without a single character of text (a scan, or pictures only) ends with zero chunks and a
  warning. The screen shows No text, not a failure. The warning is
  `No text layer — a scanned PDF? Standard (AI) reads scans` when the original is a PDF, and
  `No text in the file` when it is the PDF rendition of an office file. When only some pages are
  empty, the warning is `N of M pages have no text`.
- A file that cannot be read is a `Reject`. The message is one line for the screen, and the
  library's own text goes to `detail`, which only reaches the log.

  | Cause | Message |
  |---|---|
  | Empty file | `The file is empty` |
  | Password | `The PDF is password-protected` |
  | Not a PDF, or damaged | `Can't open this PDF — it may be damaged` |
  | Any other failure to open | `Can't open this PDF` |
  | More than 5,000 pages | `The PDF has N pages — the limit is 5,000` |
  | Reading takes over 300 seconds | `Reading the PDF took longer than 300 seconds` |

- The two limits exist because a whole-document read holds the PDFium lock, so one huge or very
  slow PDF would hold up all other PDF work in the process. Change them with
  `SERGO_PDF_MAX_PAGES` and `SERGO_PDF_MAX_SECONDS`.
- A page whose text layer is broken is detected by `textcheck.looks_broken`. When a PDF font has
  no character map, the text comes out as unrelated characters while the page picture looks fine.
  - If every page that has text is broken, the job ends with zero chunks (No text) and the
    warning `The text layer is broken (the font has no character map) — Standard (AI) reads the
    page picture`.
  - If only some are, the text is kept and the warning is `N of M pages have text that looks
    broken — Standard (AI) reads the page picture instead`. The page is not dropped, because on
    some pages only a stamp or a watermark is broken and the body is fine.
  - The check looks at the letters outside Latin and needs at least 20 of them. A page is broken
    when the two most common scripts cover less than 70% of those letters, or when over 10% of
    them are rare Han characters (CJK Extension A) on a page that is less than 80% Han. Real text
    sticks to one or two scripts.
- Each page records whether it has to be viewed in the original (`metadata.view`) and the numbers
  behind that verdict (`chars`, `figure`, `paths`, `objects`). The rule is
  `sergo_processor.page_view.needs_view`, which works from the PDFium objects on the page. Its
  thresholds are in that module. Only the text layer is read here, so a page with many table or
  chart lines (300 paths or more) is flagged too. A page with nothing drawn on it is not flagged.
- A page without text stays as an empty piece (`split_pages(keep_empty=True)`), so its `view`
  flag is kept. Empty pieces are not indexed.

Versions: 1.2 made the page splitter the default.

## read-docx.python-docx

- Reads the docx itself. No PDF is involved. python-docx opens the package (relationships,
  styles, Word sections), and the body is walked as lxml elements: paragraphs and tables in
  document order.
- Style facts are put in a table once per document (`read_docx/styles.py`). python-docx's
  `p.style` searches styles.xml again on every call, which took about 70% of the time on large
  documents. The table made reading 6.5 to 9.4 times faster.
- Text inside wrapper elements is read: content controls (`w:sdt`), tracked insertions and text
  moved in (`w:ins`, `w:moveTo`), `w:smartTag`, `w:customXml` and `w:fldSimple`. Deleted text,
  field codes and the legacy copy of a drawing (`mc:Fallback`) are not read. The placeholder text
  of an unfilled content control (`w:showingPlcHdr`) is left out.
- Headings get `#`. A paragraph is a heading by its style name (Title, Heading N), by the style
  id `HeadingN` when the file has no style definitions, or by its outline level (`outlineLvl`),
  which covers styles a user renamed and localized style names.
- List items get the number Word draws: "1.2", "(a)", "iv.". It is counted from numbering.xml
  (`read_docx/numbering.py`): lists that share an `abstractNum` are counted together, and
  `startOverride`, overridden levels and lists inherited from a style are followed. Checked
  against PDFs that LibreOffice rendered from files not seen before, 2,509 of 2,510 labels
  matched. Bullets get `- `. A numbered heading keeps its number in the section name
  (`3.1 Background`).
- Tables become Markdown tables. The first row is the header and `|` is escaped. A vertical merge
  repeats its value, so every row keeps its context. A horizontal merge keeps the value in the
  first column only. Broken markup, such as a vertical merge with nothing above it or a
  `gridSpan` that is not a number, is read the way it looks (the cell's own text, one column
  wide). The file is not rejected for it. A table inside a cell stays in that cell as
  "cell / cell; row".
- A text box becomes lines after the paragraph it is anchored to. Footnotes and endnotes leave
  `[^1]` or `[^e1]` at the reference, and `[^1]: text` follows right after that paragraph, or
  after the table when the reference is in one. The note then stays in the same chunk as its
  reference.
- Tables of contents are left out (TOC and Contents styles, and TOC content controls). The
  headings already name their sections, and a table of contents would only add a chunk that
  matches every heading word.
- The text is divided into sections at headings. No chunk crosses a section, and the first chunk
  of a section starts with its heading. `metadata.heading` carries the section's heading.
  Consecutive headings (a chapter, then a section) make one section named after the innermost
  heading, so no chunk holds only a heading.
- Headers and footers go into one "Headers and footers" section after the body: those of every
  Word section, first-page and even-page ones included, each distinct text once. Comments and
  text inside pictures are not read.
- Pages are estimates (`read_docx/pages.py` and `sergo_processor.page_numbers`). A docx has no
  pages, so each chunk gets a page proportional to its character position, marked with
  `metadata.page_estimated`.
  - The page total is the one Word recorded: Pages in docProps/app.xml, or, when that is 1 or
    less, the number of page break marks plus 1.
  - That value can be stale. When it is outside half to twice the total that the character count
    suggests (1,857 characters per page, the median over 115 sample documents), the character
    count is used.
  - The headers and footers section goes on the last page.
  - Once the document has a PDF rendition, each chunk's page becomes its page in the rendition
    and the marker is removed (`page_numbers.align_document`).
- A document without text ends with zero chunks and the warning
  `No text in the document — pictures only? Standard (AI) reads them`.
- A file that cannot be read is a `Reject`, since the same file fails the same way every time.

  | Cause | Message |
  |---|---|
  | Empty file | `The file is empty` |
  | An OLE file: password-protected, or an old .doc | `This Word file is password-protected, or is an old .doc renamed to .docx` |
  | Not a zip package | `This isn't a Word file — it may be damaged or renamed` |
  | A part is missing | `This Word file is missing parts — it may be damaged` |
  | Broken XML, or nesting deeper than lxml's 256 levels | `This Word file's XML can't be read — it may be damaged` |
  | Any other failure to open | `Can't open this Word file` |
  | python-docx or lxml fails while the body is read | `Can't read this Word file's contents — it may be damaged` |

  An exception raised by this image's own code is not turned into a `Reject`. It propagates, so
  the job is retried and the traceback stays in the log: a fix can make the job succeed.
- The module map is in the docstring of `read_docx/__init__.py`.

Versions: 1.1 added headers and footers. 1.3 added wrapper elements, text boxes, footnotes, list
numbers, skipping tables of contents, and the merged cell rules. 1.4 added estimated pages. The
changes of 1.3 were measured on 299 English docx files in three sets (one to find the rules, one
to check them, one measured once at the end): the share of footnote text that was read went from
between 6% and 32% to 100%, about 40% of the documents had list numbers to restore, and about 22%
had table of contents lines to leave out.

## read-pptx.python-pptx

- Reads the pptx itself. No PDF is involved. python-pptx opens the package (relationships,
  layouts, notes), and each slide's shape tree is walked as lxml elements. python-pptx's
  `slide.shapes` does not yield the shapes inside groups or inside `mc:AlternateContent`.
- On open, the file is copied in memory to a zip in which pictures, videos and embedded files are
  empty entries (`read_pptx/opening.py`). python-pptx reads every entry into memory: on a 76 MB
  deck this took memory from 427 MB down to 268 MB. EMF and WMF files are kept, because their
  text is read.
- One slide is one page: `page` is the slide number. Hidden slides are read too and keep their
  place (`metadata.hidden`). The PDF rendition also contains hidden slides, so the page numbers
  agree with it. A slide that presentation.xml lists but whose part is missing is an empty page.
  python-pptx's `prs.slides` would stop the whole deck with a KeyError.
- The title placeholder comes first, with `#`, and is also `metadata.heading`. The other shapes
  follow by position: top to bottom, and left to right when their tops are within a twentieth of
  the slide height. A placeholder without a position takes it from the layout, then the master.
  The paragraphs of a content placeholder become a `- ` list, indented by level. Text boxes and
  subtitles stay as they are.
- Also read:
  - Shapes inside groups. Their coordinates are mapped through `chOff` and `chExt`.
  - The `mc:Choice` of an `mc:AlternateContent`, such as a text box with an equation.
    `mc:Fallback` is a picture of the same thing.
  - Tables, as Markdown. A vertical merge repeats its value and a horizontal merge keeps it in
    the first column only, the same as docx.
  - Charts, chartex charts included: a `Chart: title (axis / axis)` line, then a table with one
    row per category and one column per series. Values follow the chart's number format, so a
    date stored as an Excel serial number is written as a date. Rows beyond 120 are only counted,
    because a time series can run to tens of thousands of characters on one slide.
  - SmartArt: the points of its data part as an indented list, in the tree order of the
    connections.
  - The text records of EMF and WMF pictures: an Excel table pasted as a picture, or the preview
    of an OLE object. Many such pictures write every character as its own record, so the words
    are put together again from the gaps between characters.
- Speaker notes follow the slide text under `Notes:`, so they land in the same chunk. The slide
  image, slide number, header, footer and date placeholders of the notes page are left out.
- Slide number and date placeholders are dropped. Footer text, and layout and master text that is
  not in a placeholder (an organization name, a slogan), is written once, on the first slide that
  shows it.
- The alt text of pictures is not read. Most of it was auto-generated descriptions, picture
  addresses and file paths.
- Each page records whether it has to be viewed in the original (`metadata.view`) and the numbers
  behind the verdict (`chars`, `figure`, `pictures`, `charts`, `smartart`, `drawings`), counted
  from the shapes (`read_pptx/view.py`). Pictures on layouts and masters (logos, backgrounds) and
  the slide background picture do not count toward the covered area. The thresholds are those
  of the PDF rule, applied to shapes, with these differences: a picture counts from 15% of the
  slide, not 25%, because logos are not counted here, and any chart, or ten shapes without text
  (a diagram drawn with shapes), makes a slide one to view. A slide without text stays as an
  empty piece (`split_pages(keep_empty=True)`).
- A deck without any text ends with zero chunks and the warning
  `No text in the slides — pictures only? Standard (AI) reads them`.
- A file that cannot be read is a `Reject`.

  | Cause | Message |
  |---|---|
  | Empty file | `The file is empty` |
  | An OLE file: password-protected, or an old .ppt | `This PowerPoint file is password-protected, or is an old .ppt renamed to .pptx` |
  | Not a zip | `This isn't a PowerPoint file — it may be damaged or renamed` |
  | Strict Open XML (relationship types start with `purl.oclc.org/ooxml/`), which python-pptx cannot open | `This PowerPoint file is saved as Strict Open XML — save it as a normal .pptx, or process it with Standard (AI)` |
  | A package that is not a presentation, such as the theme file of a document saved as a web page | `This isn't a PowerPoint presentation` |
  | A part is missing | `This PowerPoint file is missing parts — it may be damaged` |
  | Broken XML | `This PowerPoint file's XML can't be read — it may be damaged` |
  | Any other failure to open | `Can't open this PowerPoint file` |
  | python-pptx or lxml fails while the slides are read | `Can't read this PowerPoint file's contents — it may be damaged` |

  As with docx, an exception raised by this image's own code propagates and the job is retried.
- A file whose content is a .ppsx or .potx is read. python-pptx's `Presentation()` refuses those
  by content type, but their main part is the same PresentationPart, so the reader opens the
  package without that check.
- The module map is in the docstring of `read_pptx/__init__.py`.

Why the original and not the PDF rendition: measured on 300 English decks in three sets, reading
the original kept 99.8% to 99.9% of the slide text (97.3% to 98.1% through the PDF), read the
speaker notes and hidden slides that the PDF route did not have, gave tables and chart values
their structure, and took about a thirtieth of the time, since there is no conversion to wait
for.

## read-text.plain

- Takes the body without parsing and cuts it with `split_pages`. `\r\n` line breaks become `\n`.
- A text file has no pages, so each chunk gets a page estimated from its character position,
  marked with `metadata.page_estimated`. With a single page, a long text would be handled as one
  block by everything that reads a document page by page.
- A file that is not UTF-8 is tried as CP949. If it is neither, the undecodable bytes are
  replaced and the warning is `Some bytes could not be decoded and were replaced`.

Versions: 1.1 made the page splitter the default. 1.2 added estimated pages.

## transcribe-page.llm

A model writes each page as Markdown. The PDF is cut into one-page PDFs, and the pages are sent
one at a time. No context from earlier pages is passed on.

- The pool is `io`: the work is waiting for responses, so it has many slots and is kept apart
  from the parsers. Cutting a page out (`_page_pdf`) and drawing it (`_page_png`) run through
  `asyncio.to_thread`.
- `uses_model = True`. Model choice, measuring, estimates and credits apply only to rule rows
  that point at this processor. The default tokens per page (3,100 in, 1,200 out) are the last
  fallback for an estimate, used until there are measured values. They are the mean over 667
  pages transcribed as one-page PDFs with gpt-5.6-luna.
- A job without a model is rejected:
  `No model on this job — approve it with a preset that picks a model`.
- The version looks like `2.3+prompt5+pypdfium2-5.14.0`, so the processing history shows which
  prompt read a document. If a rule replaced the prompt, the text is in the job's options. 2.3
  made the page splitter the default.
- After each page, `ctx.progress` stores the page's result and usage as a part and checks for
  cancellation. A cancellation is noticed at most one page late. A retry skips the pages in
  `ctx.done_parts`, so they are not sent, or billed, twice.

### How a page is sent

- By default a page goes as a one-page PDF. The provider then gives the model both the text layer
  and the page picture. Compared with a PNG of the same page, this was more accurate, and about
  37% cheaper per page with gpt-5.6-luna because it used fewer reasoning tokens.
- A picture is the fallback: a PNG at 200 dpi, scaled down so the longer side is at most 1,568
  pixels. These are the rendering settings of D-RAC (arXiv:2609.24220).
  - If the reply hits the output cap or is empty, the PDF is sent once more, and after that a
    picture. On a table of contents page with thousands of dot leader characters in its text
    layer, PDF input repeated one character up to the cap, while the picture finished.
  - If the provider does not take PDFs, the remaining pages of the job go as pictures, and the
    job gets the warning `The model didn't take PDF pages — sent pictures from page N on`.
  - A cut-off or empty reply cost money too, so the usage of every try is added up.
- A page with a broken text layer (`textcheck.looks_broken`, for example a PDF made from an hwp
  file whose font has no character map) goes as a picture from the start. Given the PDF, the
  model copied the broken characters. The job warning is
  `N of M pages had a broken text layer — read from the page picture`.
- A page that is still cut off after every try keeps what arrived, with the warning
  `Page N was cut off at the output limit`. A code fence around the reply is removed.
- A model sometimes answers an empty page with one line such as "No content … could be read"
  (`_NOTHING`), or copies only the frame of an empty table. Such a reply becomes an empty page,
  so it is not found as body text. If every page is empty, the job ends with zero chunks (No
  text) and the warning `The model found no text on any page`. It is not a failure.

### Prompt

- The default prompt is a file, `processor_baseline/llm/prompts/transcribe-N.md`, and one file is
  one version. Do not edit a file: add a new one and raise `PROMPT_VERSION`. `{page}` and
  `{total}` are filled in.
- Prompt versions:
  - 1: the first prompt. It lived in the code and has no file.
  - 2: from Appendix A.1 of D-RAC (arXiv:2609.24220, CC BY 4.0), in a variant that writes tables
    as Markdown tables and repeats the value of merged cells. The page annotation rules were
    removed, and a rule to keep the original wording was added.
  - 3: 2 plus "a page without text gets an empty answer".
  - 4: the last line of the reply is `<!-- sergo: visual=yes|no -->`: whether the page has
    pictures or charts that were not turned into text. The line stays in the part's text, so it
    survives a retry. It is taken off when the chunks are made and becomes `metadata.view`.
    Without the line, the PDFium measurements decide (`page_view.needs_view`).
  - 5: the rule that ignored pictures and charts now asks for a `Figure:` block per chart: its
    title, axes and units, legend, the values that can be read and the trend, and only what is
    visible. A page with nothing but a chart gets that block. On ViDoRe V3 this raised search
    hit@10 by 1.7 points for 3% more cost.

### Model calls

`processor_baseline/llm/adapters/` has one module per API style, chosen by the job's `model.api`.
`base.py` holds what they share.

| `model.api` | Module | Serves | PDF | Picture | Refusal |
|---|---|---|---|---|---|
| `openai` | `openai.py` | OpenAI, OpenAI-compatible servers, the fake provider | `input_file` of the Responses API | chat/completions | Cannot be detected |
| `anthropic` | `anthropic.py` | Claude | `document` block | `image` block | `stop_reason` is `refusal` |
| `gemini` | `gemini.py` | Gemini API (google-genai SDK) | `inline_data` | `inline_data` | A safety or recitation block: `finish_reason` such as `SAFETY` or `RECITATION`, or a `block_reason` in `prompt_feedback` |

- Each style has its own adapter because PDF input and refusals differ between them, and the
  OpenAI-compatible endpoints of Anthropic and Gemini offer neither. An adapter is about the size
  of one function.
- Gemini's thinking tokens are added to the output usage, because they are billed as output.
- The key arrives sealed on the job row (`model_api_key`, copied by the API at approval) and is
  opened with `sergo_processor.sealed.unseal`. The master key is `/secrets/master.key`
  (`SERGO_SECRET_KEY_FILE`). In compose, only `baseline-io` mounts the `secrets` volume. An
  OpenAI-compatible server (`openai` with an endpoint) also runs without a key. A missing key, or
  one that cannot be opened, is a `Reject` whose message says where to fix it (Admin › Models).
- Failures are mapped to the three that `job.run` knows.

  | What happened | Result |
  |---|---|
  | 429 | `RateLimited`, with the wait the provider gave: the `retry-after` header, or `RetryInfo` in the body for Gemini. No attempt is used |
  | 429 from OpenAI with `insufficient_quota` or `credit_balance_exhausted` | `Reject`: `{provider} has no credits left … — add credits with the provider, then process again`. Waiting does not bring credits back, and as `RateLimited` the job would stay Queued forever |
  | 400, 404, 415 or 422 when a PDF was sent | The provider does not take PDFs, or has no Responses API. The page is sent again as a picture |
  | 400, 401, 403, 404 or 422 otherwise | `Reject`: `{provider} refused the request ({status}): …`. A refused key (401, 403) is always a `Reject` |
  | Any other error status | `Retry` |
  | A dropped connection or a timeout | `Retry` |

  The SDK's own retries run first (`SERGO_AI_SDK_RETRIES`, default 2). For Gemini the SDK does
  not resend a 429: it cannot read how long to wait, so a resend would only use up quota.
- A declined page is kept as an empty result with the warning
  `Page N was declined by the model`, and the job goes on. After the last page, the job fails
  with `The model declined N of M pages` if more than `refusal_limit` of the pages were declined.

### Options

Besides the [shared options](#options-every-processor-takes). The defaults are in the code
(`TranscribeOptions`), and a preset rule can override them.

| Option | Default | |
|---|---|---|
| `send_as` | `pdf` | `pdf` or `png`: how each page goes to the model |
| `dpi` | 200 | Resolution of the picture (50 to 300) |
| `max_side` | 1568 | Longest side of the picture in pixels (256 to 8192). Larger pages are scaled down |
| `max_tokens` | 16000 | Output cap per page (100 to 32000). It bounds the cost. It is generous because reasoning tokens share the cap |
| `refusal_limit` | 0.5 | The job fails when more than this share of the pages is declined |
| `prompt` | `prompts/transcribe-5.md` | What the model is asked to do with each page |

### Fake provider

`python -m processor_baseline.llm.fake --port 8080` is an OpenAI-style server for development,
demos and tests: it shows AI processing and its failures over real HTTP at no cost. It is the
`fake-llm` service in `compose.override.example.yaml`. Copy that file to enable it, then connect
it in Admin › Models as OpenAI-compatible at `http://fake-llm:8080/v1`.

The model name selects the behavior:

| Model | Behavior |
|---|---|
| `fake` | A fixed text and usage (1,000 input tokens, 200 output tokens) |
| `fake-slow` | 2 seconds per call, to see a cancellation noticed between pages |
| `fake-429` | Every other call gets a 429 with `retry-after: 1` |
| `fake-500` | Always 500: the job fails after its retries |
| `fake-no-credit` | Always 429 `insufficient_quota`: the job fails without waiting |
| `fake-png` | No Responses API, so a PDF gets a 404 and the page is sent again as a picture |
| `fake-embed` | `/embeddings`: word counts hashed into 16 dimensions, so texts that share words are close |
| `fake-rerank` | `/rerank`: the share of the query's words found in the document |

The API key selects a behavior too. `bad` gets a 401 on every request. `revoked` passes
`GET /models` and gets a 401 on calls, like a key revoked after it was saved. A missing key is
accepted. The details are in the module's docstring.

## Environment variables

| Variable | Default | |
|---|---|---|
| `SERGO_DATABASE_URL` | required | The database |
| `SERGO_DATA_DIR`, `SERGO_S3_*` | `/data` | The file store, shared with the API |
| `SERGO_PROCESSOR_DB_POOL` | 3, 4 or 6, by the pools served | Cap on DB connections of the process. In compose: `SERGO_BASELINE_CPU_DB_POOL` and `SERGO_BASELINE_IO_DB_POOL` |
| `SERGO_PROCESSOR_LEASE` | 300 | Length of a job's lease in seconds. The holder extends it while the job runs |
| `SERGO_PROCESSOR_POLL` | 60 | Seconds between polls of the queue |
| `SERGO_PDF_MAX_PAGES` | 5000 | A PDF with more pages is rejected |
| `SERGO_PDF_MAX_SECONDS` | 300 | A PDF that takes longer to read is rejected |
| `SERGO_AI_SDK_RETRIES` | 2 | How often a model SDK resends a failed request by itself |
| `SERGO_SECRET_KEY_FILE` | `/secrets/master.key` | The master key that opens provider keys. Only the io pool needs it |

The tokenizer of the page splitter (o200k) is baked into the image (`TIKTOKEN_CACHE_DIR`), so no
job downloads it. Compose settings for the two services (replicas, memory limits) are in the
[configuration docs](https://sergohq.com/docs/configuration/) under "Processors".

## Tests

- Run `uv run pytest` in this directory. The image has its own lock file. No model is called.
- `python -m processor_baseline.main announce` needs a database, and prints what the image
  announces.
- The scripts that measure docx and pptx reading on real documents are not part of the source
  release, because they depend on sample files that are not distributed.
