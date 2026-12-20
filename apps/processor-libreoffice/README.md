# LibreOffice image

One converter, `convert-office.libreoffice` (`processor_libreoffice/convert_office.py`), which
turns an office file into its PDF rendition. It is a convert processor with
`output_format = "pdf"`, so it takes render jobs only. Chunks are the job of the PDF processor
that reads the rendition, in the [baseline image](../processor-baseline/README.md). A preset rule
names only the format to read (`read_as = pdf`), and the system picks this converter. The rules of
renditions (where they are stored, one per document and format, queueing the jobs that waited)
are in the sergo-processor [internals](../../packages/processor/docs/internals.md), section
"Renditions: office files are read through a PDF".

- Formats: pptx, docx, xlsx, ppt, doc, xls, odt, odp, ods.
- LibreOffice is hundreds of MB, uses a lot of memory and has its own license (MPL), so it is not
  in the baseline image. Compose runs it as its own service, `libreoffice`. Its `mem_limit`
  (`SERGO_LIBREOFFICE_MEM`, default 2g) and its slots (`SLOTS` in `main.py`, 2) are set together:
  when raising one, raise the other. The image installs only Debian's `-nogui` packages and the
  fonts listed below.
- While the service is stopped, render jobs wait as `queued`.
- `processor_libreoffice/main.py` defines one pool, `convert`, with 2 slots and one DB connection
  per slot. The command line and the loop are `sergo_processor.serving.main`:
  `python -m processor_libreoffice.main serve` is the container's CMD, and `announce` writes the
  processor to the registry and exits. The process caps its DB connections at 3 (one per slot
  plus one for polling). `SERGO_PROCESSOR_DB_POOL` overrides that, and compose sets it from
  `SERGO_LIBREOFFICE_DB_POOL`.
- Each conversion is a soffice child process, so a slot really takes its own share of CPU and
  memory.
- The announced version is `1.1+lo` followed by the version that `soffice --version` prints, for
  example `1.1+lo25.2.3.2`, or `1.1+lo-unknown` when it cannot be read.

## Conversion

- The command:

  ```
  soffice --headless --norestore --nologo -env:UserInstallation=file:///tmp/lo-{n} --convert-to pdf --outdir {workdir} {original}
  ```

- Presentations (pptx, ppt, odp) are exported with their hidden slides:
  `--convert-to 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'`.
  The default filter leaves hidden slides out, which shifts every page after the first hidden
  slide by one against the slide numbers. With them, a page of the rendition is the slide number,
  the same as the chunk pages of `read-pptx.python-pptx`. This is version 1.1. A rendition made by
  1.0 lacks the hidden slides, and the API has it made again when such a pptx is next processed
  from the original.
- soffice runs one instance per profile (`UserInstallation`). Each job borrows an idle profile,
  `lo-0`, `lo-1` and so on under `/tmp`, or makes a new one when none is idle. The slots in
  `main.py` set how many conversions run at once, so the number of profiles stops there. When a
  profile is borrowed its `.lock` is removed, so a lock left by an instance that died does not
  block the next job. Profiles disappear with the container.
- Success is judged by the file, not the exit code. soffice can exit with 0 and leave no file (an
  unsupported format, a password), and can exit with an error after writing one.
- Exit code 81 means soffice wants to restart after creating a new profile. The command is run
  once more within the same job.
- Without a PDF, the job ends in one of two ways.
  - soffice was killed by a signal (running out of memory, for example): `Retry` with
    `LibreOffice was killed (signal N)`. If the same file kills it every time, the job's attempt
    limit ends the retries.
  - Anything else: `Reject` with `The file may be damaged or password-protected`. The exit code
    and the end of soffice's output go to `detail`, which only reaches the log. For the jobs that
    waited for the rendition, the queue puts `Conversion to .pdf failed: ` in front of the
    message.
- LibreOffice opens a file by its content, not its extension. Plain text uploaded as `.docx`
  still becomes a PDF, and the job is done.
- A conversion that passes the timeout (`SERGO_LIBREOFFICE_TIMEOUT`, default 300 seconds) is
  killed and the job gets `Retry` with `LibreOffice timed out after 300s`. The whole process
  group is killed (`start_new_session` and `killpg`): `soffice` is a wrapper script that starts
  `soffice.bin`, and killing the wrapper alone leaves the child holding the pipe. A cancelled job
  kills the group the same way.
- The pages of the PDF are counted with pypdf and returned as `File(page_count=n)`. Estimates for
  model jobs are based on that number. If the pages cannot be counted, the count is None and the
  conversion still succeeds.

## Environment variables

| Variable | Default | |
|---|---|---|
| `SERGO_DATABASE_URL` | required | The database |
| `SERGO_DATA_DIR`, `SERGO_S3_*` | `/data` | The file store, shared with the API |
| `SERGO_LIBREOFFICE_TIMEOUT` | 300 | Seconds one conversion may take |
| `SERGO_SOFFICE` | `soffice` | The soffice executable |
| `SERGO_PROCESSOR_DB_POOL` | 3 | Cap on DB connections of the process |
| `SERGO_PROCESSOR_LEASE` | 300 | Length of a job's lease in seconds |
| `SERGO_PROCESSOR_POLL` | 60 | Seconds between polls of the queue |

The compose settings of the service (replicas, memory limit) are in the
[configuration docs](https://sergohq.com/docs/configuration/) under "Processors".

## Fonts

- Installed: `fonts-noto-cjk`, `fonts-dejavu-core`, and substitutes that have the same character
  widths as the Office default fonts: `fonts-liberation` (Arial, Helvetica, Times New Roman,
  Courier New), `fonts-crosextra-carlito` (Calibri) and `fonts-crosextra-caladea` (Cambria).
  fontconfig's own `30-metric-aliases.conf` maps the Latin names to them.
- `fonts/35-sergo-office-aliases.conf` adds Calibri Light → Carlito, and maps Korean, Japanese
  and Chinese font names (Malgun Gothic, Gulim, Batang, HCR Batang, MS PGothic, SimSun and
  others, under their native names too) to the Noto CJK face of the same style. A name that is
  not known falls to DejaVu Sans. That includes Verdana, Segoe UI and Aptos, for which no free
  font has matching widths.
- To check where a name goes: `docker compose exec libreoffice fc-match "Calibri"`.

Why these fonts:

- Only fonts with matching widths. When the substitute is wider, a title of several lines
  overflows the top of the page, so its first line is cut off and is missing from the text layer
  too. Axis labels are cut as well. This was seen on public presentation decks drawn with DejaVu,
  and with the fonts above every cut title came back. Fonts with different widths overflow the
  same however many are installed, and each one added makes the substitution for unknown names
  less predictable, so renditions would differ from build to build.
- DejaVu is installed explicitly. fontconfig requires DejaVu "or" Liberation, so installing
  Liberation alone leaves DejaVu out, and unknown names would go to the monospace Liberation
  Mono.
- `ttf-mscorefonts-installer`, the real Microsoft fonts, is not used. It is not in Debian trixie
  main, and the license for redistributing those fonts inside an image is unclear.
- What fonts do not fix: some native charts are drawn with 1 to 41 or "Series1" on the axis where
  the years should be, or lose their x-axis labels. That comes from LibreOffice's chart import.

## Keeping documents from calling out

If LibreOffice fetched the remote pictures and data that a document links to, the server would
call addresses chosen by the document: the API and Postgres on the compose network, the internal
network, a cloud metadata address (SSRF). This was reproduced: converting a docx that links a
remote picture through `r:link` sent OPTIONS and GET requests to that address.

- `config/sergo-lockdown.xcd` is installed in LibreOffice's system configuration
  (`/usr/lib/libreoffice/share/registry/`). Its settings are `finalized`, so the per-job profiles
  cannot override them.
  - `BlockUntrustedRefererLinks` blocks links that leave a document which is not in a trusted
    location. With it, the docx above made no request, also when a profile tried to turn the
    setting off.
  - `DisableMacrosExecution`, and `MacroSecurityLevel` 3: no macro runs.
- Tested: a remote picture (blocked by that one setting), and Writer's `INCLUDETEXT` field and
  Calc's `WEBSERVICE()`, which made no request even without the setting. The link update settings
  of Writer and Calc (`Content/Update/Link`) are not set: they made no difference to the picture
  request, and what their values mean could not be confirmed.
- The container's network is not cut off. On an internal network that reaches only Postgres, the
  converter could not reach an S3 store or an external Postgres. So a reference that these
  settings do not block still goes out.
- To test again: start a server that only logs requests (`python -m http.server`) on the stack's
  network, make a docx that links a picture at its address, convert it in this container with
  `soffice --convert-to pdf`, and read the server's access log.

## Tests

- Run `uv run pytest` in this directory. The image has its own lock file. The tests check the
  converter's decisions with a shell script that imitates soffice
  (`tests/test_convert_office.py`).
- The real conversion is checked inside the image: run
  `python -m processor_libreoffice.main announce`, then upload an office file through the stack.
- The script that measures conversion time, peak memory and page counts over sample files is not
  part of the source release.
