from sergo_processor.split import Page, PageSplitter, Piece, SplitOptions, count_tokens, split_pages

WINDOW = {"splitter": "window"}


def test_split_respects_size_overlap_and_pages():
    words = " ".join(f"w{i}" for i in range(200))  # ~1000 chars
    pieces = split_pages([Page(1, words), Page(2, ""), Page(3, "short")], SplitOptions(chunk_size=300, overlap=50, **WINDOW))
    assert all(len(p.text) <= 300 for p in pieces)
    assert [p.page for p in pieces][-1] == 3 and pieces[-1].text == "short"
    first_page = [p for p in pieces if p.page == 1]
    assert len(first_page) >= 4
    # neighbours overlap: the last words of a piece open the next one
    tail = first_page[0].text.split()[-1]
    assert tail in first_page[1].text.split()[:15]
    # never cut inside a word
    assert all(not p.text.startswith("w") or p.text.split()[0].startswith("w") for p in first_page)
    assert " ".join(p.text for p in first_page).count("w199") >= 1


def test_split_hard_breaks_without_whitespace():
    pieces = split_pages([Page(1, "x" * 1000)], SplitOptions(chunk_size=400, overlap=0, **WINDOW))
    assert [len(p.text) for p in pieces] == [400, 400, 200]


def test_page_metadata_rides_on_every_piece_and_pages_may_have_no_number():
    pieces = split_pages([Page(None, "a " * 300, {"heading": "Intro"}), Page(None, "b")],
                         SplitOptions(chunk_size=200, overlap=0, **WINDOW))
    assert {p.page for p in pieces} == {None}
    assert [p.metadata for p in pieces][:-1] == [{"heading": "Intro"}] * (len(pieces) - 1)
    assert pieces[-1].metadata == {}
    pieces[0].metadata["x"] = 1  # each piece has its own copy
    assert pieces[1].metadata == {"heading": "Intro"}


def test_context_for_file_fills_what_a_job_would(tmp_path):
    from sergo_processor.processor import Context, NoOptions

    f = tmp_path / "Deck.PPTX"
    f.write_text("x")
    ctx = Context.for_file(f, target="pdf")
    assert (ctx.ext, ctx.document.name, ctx.target, ctx.workdir.is_dir()) == ("pptx", "Deck.PPTX", "pdf", True)
    assert isinstance(ctx.options, NoOptions)
    assert Context.for_file(f, SplitOptions(chunk_size=300), ext="txt").options.chunk_size == 300


def test_keep_empty_leaves_one_empty_piece_per_page_with_its_metadata():
    pages = [Page(1, "", {"view": True}), Page(2, "text", {"view": False}), Page(None, "", {})]
    pieces = split_pages(pages, SplitOptions(), keep_empty=True)
    assert [(p.page, p.text, p.metadata.get("view")) for p in pieces] == [(1, "", True), (2, "text", False)]
    assert split_pages(pages, SplitOptions()) == [Piece("text", 2, {"view": False})]


# ── page splitter ───────────────────────────────────────────


def _para(i: int, n: int = 40) -> str:
    return " ".join(f"word{i}-{j}" for j in range(n)) + "."


def test_page_splitter_keeps_a_page_under_the_cap_whole():
    text = "# Title\n\n" + _para(1) + "\n\n" + _para(2)
    pieces = split_pages([Page(1, text), Page(2, "short")], SplitOptions())
    assert [(p.page, p.text) for p in pieces] == [(1, text), (2, "short")]


def test_page_splitter_breaks_at_paragraphs_without_a_tail():
    paras = [_para(i) for i in range(12)]
    out = PageSplitter(max_tokens=200).split("\n\n".join(paras))
    assert len(out) >= 3
    assert all(count_tokens(t) <= 200 for t in out)
    # cut only at paragraph boundaries: joined, the pieces give back the text
    assert "\n\n".join(out) == "\n\n".join(paras)
    # no tail: even the smallest piece is over 1/8 of the cap
    assert min(count_tokens(t) for t in out) > 200 // 8


def test_page_splitter_keeps_a_heading_with_what_follows():
    text = "\n\n".join([_para(0, 60), "## Budget", _para(1, 60), _para(2, 60)])
    out = PageSplitter(max_tokens=160).split(text)
    heads = [t for t in out if "## Budget" in t]
    assert len(heads) == 1 and not heads[0].rstrip().endswith("## Budget")
    assert heads[0].startswith("## Budget")


def test_page_splitter_repeats_the_table_header():
    head = "| id | name | amount |\n|---|---|---|"
    rows = [f"| {i} | item number {i} | {i * 100} |" for i in range(60)]
    out = PageSplitter(max_tokens=150).split(head + "\n" + "\n".join(rows))
    assert len(out) >= 3
    assert all(t.startswith(head) for t in out)
    assert all(count_tokens(t) <= 150 for t in out)
    assert sum(t.count("| item number") for t in out) == 60


def test_page_splitter_cuts_a_long_paragraph_by_sentence_then_characters():
    sentences = " ".join(f"Sentence number {i} says something." for i in range(80))
    out = PageSplitter(max_tokens=100).split(sentences)
    assert all(count_tokens(t) <= 100 for t in out)
    assert all(t.endswith(".") for t in out)  # cut at sentence ends
    solid = "x" * 2000
    out = PageSplitter(max_tokens=100).split(solid)
    assert all(count_tokens(t) <= 100 for t in out) and "".join(out) == solid


def test_page_splitter_rides_metadata_and_keeps_empty_pages():
    pages = [Page(1, "", {"view": True}), Page(None, _para(1), {"heading": "Intro"})]
    pieces = split_pages(pages, SplitOptions(), keep_empty=True)
    assert [(p.page, p.metadata) for p in pieces] == [(1, {"view": True}), (None, {"heading": "Intro"})]


def test_split_options_default_to_the_page_splitter():
    assert SplitOptions().splitter == "page"
    assert SplitOptions(splitter="window", chunk_size=300).chunk_size == 300
