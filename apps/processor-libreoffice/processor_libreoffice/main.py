"""Entry point of the libreoffice image: one converter, its slots and its DB connections. The
command line (`serve`, the container's CMD, and `announce`) and the loop are
sergo_processor.serving.

soffice is a child process per job, so each slot really takes its own share of CPU and memory. When
raising SLOTS, raise the compose mem_limit (SERGO_LIBREOFFICE_MEM) with it.
"""

from processor_libreoffice.convert_office import ConvertOffice
from sergo_processor import serving
from sergo_processor.serving import Pool

IMAGE = "libreoffice"
SLOTS = 2
# DB connections per pool: one per slot, briefly, when a conversion ends. serving adds one for
# polling, so the process cap is 3.
CONNECTIONS = {"convert": SLOTS}


def pools() -> list[Pool]:
    return [Pool("convert", (ConvertOffice(),), slots=SLOTS)]


def main(argv: list[str] | None = None) -> None:
    serving.main(IMAGE, pools(), CONNECTIONS, prog="processor_libreoffice.main", argv=argv)


if __name__ == "__main__":
    main()
