"""Korean analyzer, using the engine's nori (the analysis-nori plugin).

Selected with index_config={"lexical": {"type": "nori"}}. In that case lexical starts from the
nori defaults and is not merged with the english values.
"""

from typing import Literal

from pydantic import Field

from sergo_search.backends.opensearch.lexical.base import Lexical

# POS tags to drop. nori_tokenizer emits particles and endings as tokens too, and a custom
# analyzer does not get nori_part_of_speech automatically. Left as they are, tokens such as
# "를 · 는 · 하" pile up in the index and distort IDF. Verbs and adjectives (VV, VA) are kept,
# because their stems carry meaning. The line breaks mark the boundaries between groups of
# tags, so each group keeps its own lines
# fmt: off
STOPTAGS = [
    "IC", "MAG", "MAJ", "MM", "SP", "SSC", "SSO", "SC", "SE",
    "XPN", "XSA", "XSN", "XSV", "UNA", "NA", "VSV",
    "JKS", "JKC", "JKG", "JKO", "JKB", "JKV", "JKQ", "JX", "JC",  # particles
    "EP", "EF", "EC", "ETN", "ETM",                                # endings
    "VCP", "VCN",                                                  # copulas: 이다 · 아니다
    "SF", "SY",                                                    # periods and symbols
]
# fmt: on


class Nori(Lexical):
    type: Literal["nori"] = "nori"
    decompound_mode: Literal["none", "discard", "mixed"] = "discard"
    # List of rule strings. A rule is a word followed by its decomposition, as in "세종시 세종 시"
    user_dictionary: list[str] = Field(default_factory=list)
    stoptags: list[str] = Field(default_factory=lambda: list(STOPTAGS))

    def analysis(self) -> dict:
        tokenizer = {"type": "nori_tokenizer", "decompound_mode": self.decompound_mode}
        if self.user_dictionary:
            tokenizer["user_dictionary_rules"] = self.user_dictionary
        return self._analysis_with_analyzers(
            "chunk_nori",
            ["pos_filter", "nori_readingform", "lowercase"],
            {
                "tokenizer": {"chunk_nori": tokenizer},
                "filter": {
                    "pos_filter": {"type": "nori_part_of_speech", "stoptags": self.stoptags}
                },
            },
        )
