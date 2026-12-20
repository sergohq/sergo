"""English analyzer. The default for a new definition."""

from typing import Literal

from sergo_search.backends.opensearch.lexical.base import Lexical


class English(Lexical):
    """standard tokenizer followed by possessive, lowercase, stopword and stemmer filters.

    porter2 is the same algorithm as the Snowball stemmer of Postgres english, so the two
    backends produce similar tokens. The engine's built-in english analyzer uses porter.
    """

    type: Literal["english"] = "english"
    stemmer: str = "porter2"
    stopwords: str | list[str] = "_english_"

    def analysis(self) -> dict:
        # Same order as the engine's english analyzer: strip the possessive, lowercase, remove
        # stopwords, stem
        return self._analysis_with_analyzers(
            "standard",
            ["english_possessive", "lowercase", "english_stop", "english_stemmer"],
            {
                "filter": {
                    "english_possessive": {"type": "stemmer", "language": "possessive_english"},
                    "english_stop": {"type": "stop", "stopwords": self.stopwords},
                    "english_stemmer": {"type": "stemmer", "language": self.stemmer},
                }
            },
        )
