"""Language-independent values of the lexical index, and the base the language modules share."""

from abc import abstractmethod
from typing import Literal

from pydantic import Field

from sergo_search.config import Model

# The text fields of the mapping select their analyzers by these names (mapping.py)
INDEX_ANALYZER = "chunk_index"
SEARCH_ANALYZER = "chunk_search"


class Similarity(Model):
    """BM25 parameters, with the engine defaults.

    Anserini's 0.9 and 0.4 score higher on short passages such as Wikipedia paragraphs, but lower
    on pages and chunks of documents, which are what gets indexed here (docs/config.md).
    """

    type: Literal["BM25"] = "BM25"
    k1: float = Field(1.2, ge=0)
    b: float = Field(0.75, ge=0, le=1)


class Lexical(Model):
    """Base of the per-language config models. Subclasses define type and analysis()."""

    # When only this value changes, rebuild clones the generation behind the alias and does not
    # load the documents again (write.py)
    similarity: Similarity = Similarity()
    # Rules in Solr format. "노트북, 랩탑" is two-way and "랩탑 => 노트북" is one-way. They go on
    # the search analyzer only, and the indexed tokens stay as they are. Empty by default,
    # because the rules differ from corpus to corpus
    synonyms: list[str] = Field(default_factory=list)

    # pydantic models take abstract methods without an ABC base: their metaclass is an ABCMeta
    @abstractmethod
    def analysis(self) -> dict:
        """Builds the analysis part of the index settings."""

    def _analysis_with_analyzers(
        self, tokenizer: str, filters: list[str], definitions: dict
    ) -> dict:
        """Builds the analysis settings: definitions plus the index and search analyzers.

        definitions holds the tokenizer and filter definitions of the language. Both analyzers
        run tokenizer and then filters, which name built-ins or entries of definitions.

        The synonym filter goes only at the end of the search analyzer. synonym_graph expands
        one token into several, so in the index analyzer it would shift token positions. In the
        search analyzer only, the rules can change without a reindex. The engine analyzes the
        rules with the preceding filters too, so a rule can be written in base form.
        """
        analysis = {
            **definitions,
            "analyzer": {
                INDEX_ANALYZER: {"type": "custom", "tokenizer": tokenizer, "filter": filters},
                SEARCH_ANALYZER: {
                    "type": "custom",
                    "tokenizer": tokenizer,
                    "filter": [*filters, "synonym_filter"] if self.synonyms else filters,
                },
            },
        }
        if self.synonyms:
            analysis.setdefault("filter", {})["synonym_filter"] = {
                "type": "synonym_graph",
                "synonyms": self.synonyms,
            }
        return analysis
