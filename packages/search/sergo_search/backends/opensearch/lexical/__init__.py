"""Per-language config of the lexical index.

Each language has one module that holds both its config model and its analyzer.

    base.py      language-independent values (Similarity, synonyms) and the helper that builds
                 the analysis settings with the analyzer pair (index and search)
    english.py   standard tokenizer + stemming. The default for a new definition
    nori.py      nori morphological analysis + POS filter

To add a language, add a module that subclasses Lexical and defines type and analysis(), and
put it in LexicalConfig below. The engine needs the plugin for that language.
"""

from typing import Annotated

from pydantic import Field

from sergo_search.backends.opensearch.lexical.base import Lexical, Similarity
from sergo_search.backends.opensearch.lexical.english import English
from sergo_search.backends.opensearch.lexical.nori import Nori

LexicalConfig = Annotated[English | Nori, Field(discriminator="type")]

__all__ = ["English", "Lexical", "LexicalConfig", "Nori", "Similarity"]
