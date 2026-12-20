# Notices

Sergo is licensed under [LICENSE.md](LICENSE.md), except `packages/search` and `packages/processor`,
which are under the Apache License 2.0 (the `LICENSE` file in each). It includes or builds on the work
of others, which keeps its own license.

## Included material

The page transcription prompts in `apps/processor-baseline/processor_baseline/llm/prompts/`
(`transcribe-2.md` to `transcribe-5.md`) are adapted from Appendix A.1 of:

> Uday Allu, Abhivanth Sivaprakash, Pratik Singh and Aman Manocha. "Document Retrieval-Aware Chunking
> (D-RAC): Universal Retrieval-Aware Ingestion of Enterprise Documents via PDF Normalization and
> Multimodal Markdown Conversion." arXiv:2609.24220, 2026. https://arxiv.org/abs/2609.24220

licensed under the Creative Commons Attribution 4.0 International License
(https://creativecommons.org/licenses/by/4.0/). We changed it: tables are always Markdown tables,
the page annotation rules are removed, and rules are added to keep the original wording, to return
nothing for a page without text, to mark pages with pictures that text can't capture, and to
describe each chart in a `Figure:` block. These prompts are available under the same license.

## Dependencies

The source doesn't include its dependencies. They are downloaded when you build, each under its own
license:

- Python packages, pinned in `uv.lock` and in each processor image's `uv.lock`
- npm packages for the console, pinned in `apps/console/package-lock.json`
- Container images and system packages named in `compose.yaml` and the Dockerfiles, among them
  PostgreSQL with pgvector, OpenSearch, LibreOffice (MPL-2.0), PDFium through pypdfium2, and the
  Noto CJK, DejaVu, Liberation, Carlito and Caladea fonts
