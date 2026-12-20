"""Remote OpenSearch names: built from the DB name and the definition name, and only here.

    alias        phys-<db>-<name>                 used by queries and sync. Fixed per definition
    generation   phys-<db>-<name>-<build_fp>-<n>  the actual index behind the alias

The DB name is included because OpenSearch lives outside the DB. When several DBs share one
cluster, definitions with the same name would collide on one index. For this reason the name of
a DB that uses OpenSearch must follow the identifier rule (tables.IDENTIFIER_PATTERN).
Runtime.db_name(), which reads the name, checks it.

The alias does not depend on the config, so a query that read the definition just before a
rebuild still searches under the same name. The config is recorded in the build_fp of the
generation name. build_fp is the fingerprint of the config that needs a new build, so rebuild
uses it to decide whether the current generation can be cloned (write.py). n goes up by one
with each generation of the definition.

The separator is `-` because the identifier rule does not allow that character. With `_`,
definition `b_c` of DB `a` and definition `c` of DB `a_b` would get the same name. The number
of `-` also tells an alias from a generation. Renaming the DB changes the remote names, so the
remote index has to be built again.
"""

import re

from sergo_search.errors import NotBuilt
from sergo_search.pgsql import FP

# Makes the objects this stack created easy to recognize on the backend
PREFIX = "phys"


def _head(db: str) -> str:
    return f"{PREFIX}-{db}-"


def alias(db: str, index_name: str) -> str:
    return f"{_head(db)}{index_name}"


def alias_missing(alias: str) -> NotBuilt:
    """Returns the error for a query or a write that found no alias.

    The definition has no generation: it was never built, or the remote index is gone.
    """
    return NotBuilt(f"{alias}: alias does not exist, rebuild the index first")


def generation(db: str, index_name: str, build_fp: str, n: int) -> str:
    return f"{alias(db, index_name)}-{build_fp}-{n}"


def glob(db: str) -> str:
    """Returns the wildcard that lists only the indexes of this DB."""
    return f"{_head(db)}*"


def generation_pattern(db: str, index_name: str) -> re.Pattern:
    """Returns the regex that matches this definition's generations and captures build_fp and n.

    Definition names contain no `-`, so definition `a` does not match the generations of `a_b`.
    """
    return re.compile(rf"^{re.escape(alias(db, index_name))}-({FP})-(\d+)$")
