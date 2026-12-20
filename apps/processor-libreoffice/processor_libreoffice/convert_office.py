"""Converts an office file to its PDF rendition. Runs soffice as a child process and returns the
result as a File. It takes render jobs only: chunks are the job of the PDF processor that reads the
rendition.

soffice runs one instance per profile (UserInstallation). Each job borrows an idle profile, or makes
a new one when there is none, and that is what allows parallel conversions. How many run at once is
set by the slots in main.py, so the number of profiles stops there. Profiles live under /tmp and
disappear with the container. A lock left behind by a dead instance is removed when the profile is
borrowed.
"""

import asyncio
import logging
import os
import signal
import subprocess
from asyncio.subprocess import DEVNULL, PIPE, STDOUT
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pypdf

from sergo_processor.processor import Context, File, Processor, Reject, Retry

log = logging.getLogger(__name__)

OFFICE_EXTS = ("pptx", "docx", "xlsx", "ppt", "doc", "xls", "odt", "odp", "ods")
SLIDES = ("pptx", "ppt", "odp")
# Presentations are exported with their hidden slides, so that page = slide number, the same as the
# chunk pages of read-pptx. The default filter leaves hidden slides out, which shifts every page
# after the first hidden slide by one.
SLIDES_TO_PDF = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
# Means soffice has to restart itself after creating a new profile. Not a failure: running it once
# more is enough.
RESTART_EXIT = 81
LOG_TAIL = 500


class ConvertOffice(Processor):
    id = "convert-office.libreoffice"
    name = "LibreOffice to PDF"
    description = "Converts office files to PDF with LibreOffice. The PDF is kept and reused."
    input_formats = OFFICE_EXTS
    output_format = "pdf"

    def __init__(
        self,
        soffice: str | None = None,
        timeout: float | None = None,
        profile_root: Path = Path("/tmp"),
    ) -> None:
        env = os.environ
        self.soffice = soffice or env.get("SERGO_SOFFICE", "soffice")
        self.timeout = (timeout if timeout is not None
                        else float(env.get("SERGO_LIBREOFFICE_TIMEOUT", "300")))
        self.profiles = _Profiles(profile_root)
        self.version = f"1.1+{soffice_version(self.soffice)}"  # 1.1: hidden slides are exported too

    async def run(self, ctx: Context) -> File:
        with self.profiles.borrow() as profile:
            return await self._convert(ctx, profile)

    async def _convert(self, ctx: Context, profile: Path) -> File:
        """Runs soffice until a PDF is there, once more if it asks for a restart. soffice can exit
        with 0 and still leave no file (unsupported format, password), and can exit with an error
        after writing one, so the file's existence is the success condition."""
        cmd = self._command(ctx, profile)
        rc, tail = 0, ""
        for _ in range(2):
            rc, tail = await self._exec(cmd)
            produced = sorted(ctx.workdir.glob("*.pdf"))
            if produced:
                if rc:
                    log.warning("soffice exited %d but produced %s", rc, produced[0].name)
                return File(produced[0], page_count=await asyncio.to_thread(_pages, produced[0]))
            if rc != RESTART_EXIT:
                break
            log.info("soffice asked for a restart (exit %d); running again", RESTART_EXIT)
        raise _no_pdf_error(rc, tail)

    def _command(self, ctx: Context, profile: Path) -> list[str]:
        target = SLIDES_TO_PDF if ctx.ext in SLIDES else "pdf"
        return [
            self.soffice, "--headless", "--norestore", "--nologo",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to", target, "--outdir", str(ctx.workdir), str(ctx.source),
        ]

    async def _exec(self, cmd: list[str]) -> tuple[int, str]:
        """Runs the command and returns (exit code, the end of its output)."""
        # soffice is a wrapper that starts soffice.bin, so it gets a session of its own and the
        # whole group is killed. Killing the wrapper alone leaves the child holding the pipe, and
        # communicate() never returns.
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=DEVNULL, stdout=PIPE, stderr=STDOUT, start_new_session=True
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), self.timeout)
        except TimeoutError:
            await _kill_group(proc)
            raise Retry(f"LibreOffice timed out after {self.timeout:.0f}s") from None
        except asyncio.CancelledError:
            await _kill_group(proc)
            raise
        return proc.returncode or 0, out.decode(errors="replace").strip()[-LOG_TAIL:]


class _Profiles:
    """The soffice profile directories under one root, lo-0, lo-1 and so on. A conversion borrows
    one for as long as it runs, because two instances cannot share a profile. A new one is made only
    when none is idle, so there are never more than the conversions that ran at once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._idle: list[int] = []
        self._made = 0

    @contextmanager
    def borrow(self) -> Iterator[Path]:
        if self._idle:
            slot = self._idle.pop()
        else:
            slot, self._made = self._made, self._made + 1
        try:
            profile = self.root / f"lo-{slot}"
            profile.mkdir(parents=True, exist_ok=True)
            (profile / ".lock").unlink(missing_ok=True)  # left behind by an instance that died
            yield profile
        finally:
            self._idle.append(slot)


def _no_pdf_error(rc: int, tail: str) -> Exception:
    """Returns what ends a job whose conversion left no PDF: Retry if soffice was killed, Reject
    otherwise."""
    # Killed by a signal (negative, or 128+n through the wrapper): something like running out of
    # memory, so another try may work. If the same file kills it every time, the job's attempt
    # limit ends the retries.
    signum = -rc if rc < 0 else rc - 128 if rc > 128 else 0
    if signum:
        return Retry(f"LibreOffice was killed (signal {signum})")
    # For jobs that were waiting, the queue puts "Conversion to .pdf failed: " in front, so the
    # message does not mention the conversion again.
    return Reject("The file may be damaged or password-protected",
                  detail=f"LibreOffice produced no PDF (exit {rc}){': ' + tail if tail else ''}")


def _pages(pdf: Path) -> int | None:
    """Counts the pages, which estimates for model jobs are based on. Returns None when they cannot
    be counted (shown as a failed measurement). The conversion itself still counts as a success."""
    try:
        return len(pypdf.PdfReader(pdf).pages)
    except Exception:
        log.warning("could not count pages in %s", pdf.name, exc_info=True)
        return None


async def _kill_group(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await proc.wait()


def soffice_version(soffice: str) -> str:
    """Returns the version token of `soffice --version`, which is appended to the announced version.
    Returns "lo-unknown" when it cannot be read."""
    try:
        out = subprocess.run(
            [soffice, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "lo-unknown"
    words = out.split()
    return f"lo{words[1]}" if len(words) > 1 else "lo-unknown"
