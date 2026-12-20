"""Korean morphological analysis with Kiwi (kiwipiepy).

model_type   Kiwi language model (cong, knlm, sbg, ...)
pos          POS tags to keep. Compared by the part of the tag before `-` (the irregular
             conjugation tag VV-I counts as VV)
"""

import importlib.metadata
import logging
from functools import cache

log = logging.getLogger(__name__)

VERSION = importlib.metadata.version("kiwipiepy")

DEFAULTS = {
    # Kiwi's default, none, means "the fastest model" and can change between versions, so the
    # name is pinned. The Kiwi documentation says cong is faster and more accurate than KnLM
    "model_type": "cong",
    # Keeps substantives (nouns, pronouns, numerals), verb and adjective stems, roots, foreign
    # words, Chinese characters and numbers. Drops particles, endings, affixes and adverbs,
    # the same ones the default nori stoptags drop
    "pos": ["NNG", "NNP", "NNB", "NR", "NP", "VV", "VA", "XR", "SL", "SH", "SN"],
}


@cache
def _kiwi(model_type: str):
    # Loading the model takes several seconds, so it is done once per process
    from kiwipiepy import Kiwi

    log.info("loading kiwi %s (model=%s)", VERSION, model_type)
    return Kiwi(num_workers=-1, model_type=model_type)


def tokenize(cfg: dict, texts: list[str]) -> list[str]:
    """Returns the forms of the morphemes to keep for each text, joined by spaces."""
    keep = set(cfg["pos"])
    kiwi = _kiwi(cfg["model_type"])
    return [
        " ".join(t.form for t in tokens if t.tag.split("-")[0] in keep)
        for tokens in kiwi.tokenize(texts)
    ]
