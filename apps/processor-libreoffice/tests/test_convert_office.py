"""Checks the converter's decisions with a shell script that imitates soffice. The real LibreOffice
is tested inside the image."""

import asyncio
import os
from pathlib import Path

import pytest
from processor_libreoffice.convert_office import OFFICE_EXTS, ConvertOffice

from sergo_processor.processor import Context, Reject, Retry

FAKE_HEAD = """#!/bin/sh
case "$1" in --version) echo "LibreOffice 99.9.9 fake"; exit 0;; esac
out=""; prof=""
while [ $# -gt 1 ]; do
  [ "$1" = "--outdir" ] && out="$2"
  case "$1" in -env:UserInstallation=*) prof="${1#*=}";; esac
  shift
done
src="$1"
"""


def _fake(tmp_path: Path, body: str) -> str:
    script = tmp_path / "soffice"
    script.write_text(FAKE_HEAD + body)
    script.chmod(0o755)
    return str(script)


def _ctx(tmp_path: Path, name: str = "deck.pptx") -> Context:
    src = tmp_path / name
    src.write_text("office bytes")
    return Context.for_file(src, target="pdf")


def _proc(tmp_path: Path, soffice: str, **kw) -> ConvertOffice:
    return ConvertOffice(soffice=soffice, profile_root=tmp_path / "profiles", **kw)


def test_announcement_renders_every_office_format_to_pdf(tmp_path):
    proc = _proc(tmp_path, _fake(tmp_path, "exit 0\n"))
    ann = proc.announcement()
    # It makes no chunks, it only converts
    assert (ann.id, ann.kind, ann.output_format) == ("convert-office.libreoffice", "convert", "pdf")
    assert ann.input_formats == list(OFFICE_EXTS)
    assert ann.version == "1.1+lo99.9.9"


async def test_produced_pdf_is_returned_as_file(tmp_path):
    fake = _fake(tmp_path, 'printf "%%PDF-fake" > "$out/$(basename "${src%.*}").pdf"\n')
    ctx = _ctx(tmp_path)
    out = await _proc(tmp_path, fake).run(ctx)
    assert out.path == ctx.workdir / "deck.pdf"
    assert out.path.read_text() == "%PDF-fake"


WITH_HIDDEN_SLIDES = ('pdf:impress_pdf_Export:'
                      '{"ExportHiddenSlides":{"type":"boolean","value":"true"}}')


@pytest.mark.parametrize("name, target", [
    ("deck.pptx", WITH_HIDDEN_SLIDES),
    ("old.ppt", WITH_HIDDEN_SLIDES),
    ("memo.docx", "pdf"),
])
async def test_slides_are_exported_with_hidden_slides(tmp_path, name, target):
    # Presentations are exported with hidden slides, so page = slide number. Other formats use the
    # default filter.
    fake = _fake(tmp_path, 'printf "%s" "$CONVERT_TO" > "$out/seen"; '
                           'printf "%%PDF-fake" > "$out/$(basename "${src%.*}").pdf"\n')
    fake_args = Path(fake).read_text().replace(
        '[ "$1" = "--outdir" ] && out="$2"',
        '[ "$1" = "--outdir" ] && out="$2"\n  [ "$1" = "--convert-to" ] && CONVERT_TO="$2"')
    Path(fake).write_text(fake_args)
    ctx = _ctx(tmp_path, name)
    await _proc(tmp_path, fake).run(ctx)
    assert (ctx.workdir / "seen").read_text() == target


async def test_no_output_is_reject_even_when_exit_is_zero(tmp_path):
    fake = _fake(tmp_path, 'echo "Error: source file could not be loaded"; exit 0\n')
    with pytest.raises(Reject, match="damaged or password-protected") as caught:
        await _proc(tmp_path, fake).run(_ctx(tmp_path))
    assert "could not be loaded" in caught.value.detail


@pytest.mark.parametrize("body", ["kill -9 $$\n", "exit 137\n"])
async def test_killed_soffice_asks_for_retry(tmp_path, body):
    # Something like running out of memory: the file is not assumed to be at fault
    with pytest.raises(Retry, match="killed \\(signal 9\\)"):
        await _proc(tmp_path, _fake(tmp_path, body)).run(_ctx(tmp_path))


async def test_exit_81_is_retried_once_within_the_same_job(tmp_path):
    marker = tmp_path / "started-once"
    fake = _fake(tmp_path, f"""if [ ! -f "{marker}" ]; then touch "{marker}"; exit 81; fi
printf "%%PDF-fake" > "$out/$(basename "${{src%.*}}").pdf"
""")
    out = await _proc(tmp_path, fake).run(_ctx(tmp_path))
    assert out.path.name == "deck.pdf"


async def test_timeout_kills_soffice_and_asks_for_retry(tmp_path):
    fake = _fake(tmp_path, "sleep 30\n")
    with pytest.raises(Retry, match="timed out"):
        await _proc(tmp_path, fake, timeout=0.3).run(_ctx(tmp_path))


async def test_each_concurrent_run_gets_its_own_profile(tmp_path):
    fake = _fake(tmp_path, """echo "$prof" >> "$out/../profiles.log"
sleep 0.2
printf "%%PDF-fake" > "$out/$(basename "${src%.*}").pdf"
""")
    proc = _proc(tmp_path, fake)
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    await asyncio.gather(proc.run(_ctx(a)), proc.run(_ctx(b)))
    used = {line.strip() for p in (a, b) for line in (p / "profiles.log").read_text().splitlines()}
    assert len(used) == 2 and all("lo-" in u for u in used)
    assert os.path.isdir(tmp_path / "profiles" / "lo-0")
