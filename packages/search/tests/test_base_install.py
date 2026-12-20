"""Checks that the base install (sqlalchemy, psycopg) is enough for the schema and chunk writes.

Other packages depend on this part to load chunks.
"""

import subprocess
import sys

ENGINE_ONLY = ("httpx", "pydantic", "opensearchpy", "typer", "tiktoken", "kiwipiepy")


def test_tables_and_chunks_import_without_engine_dependencies():
    code = (
        "import sys\n"
        "import sergo_search\n"
        "from sergo_search import Chunk, upsert_chunks, metadata\n"
        "import sergo_search.chunks, sergo_search.tables\n"
        f"print(','.join(m for m in {ENGINE_ONLY!r} if m in sys.modules))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""


def test_opensearch_config_imports_without_client():
    code = (
        "import sys\n"
        "from sergo_search import indexes\n"
        "indexes.defaults('opensearch')\n"
        "print('opensearchpy' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
