"""Entry point of the baseline image: its pools and their DB connections. The command line and the
loop are sergo_processor.serving.

    serve     The container's CMD. --pool cpu or --pool io serves one pool only (the compose
              services baseline-cpu and baseline-io). Without --pool it serves all of them
    announce  Writes the processors to the registry once and exits. Useful for checking the
              options schemas

To change pools or slots, edit pools(). To make the parsers faster, add replicas of baseline-cpu.
"""

from processor_baseline.llm.transcribe_page import TranscribePage
from processor_baseline.read_docx import ReadDocx
from processor_baseline.read_pdf import ReadPdf
from processor_baseline.read_pptx import ReadPptx
from processor_baseline.read_text import ReadText
from sergo_processor import serving
from sergo_processor.serving import Pool

IMAGE = "baseline"
# DB connections per pool. Only writing the chunks of a large document holds a connection for long
# (one per cpu slot). The 16 model jobs each need one briefly at the end of a page, so two plus one
# spare is enough. The process cap is the sum over the pools served, plus one for polling (6 with
# all pools). SERGO_PROCESSOR_DB_POOL overrides it in a deployment.
CONNECTIONS = {"cpu": 2, "io": 3}


def pools() -> list[Pool]:
    return [
        # Parsers are CPU work. This is one Python process, so more slots still share one core.
        # Two is enough to fill the gaps while a job waits on files or the DB.
        Pool("cpu", (ReadPdf(), ReadDocx(), ReadPptx(), ReadText()), slots=2),
        # Model calls mostly wait for responses, so the pool is generous. The per-model
        # concurrency limit is enforced by claim.
        Pool("io", (TranscribePage(),), slots=16),
    ]


def main(argv: list[str] | None = None) -> None:
    serving.main(IMAGE, pools(), CONNECTIONS, prog="processor_baseline.main", argv=argv)


if __name__ == "__main__":
    main()
