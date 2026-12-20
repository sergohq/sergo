"""What everything else stands on: configuration, the database and its tables, errors, ids,
install settings, rate limits, mail and file storage.

Nothing here imports the packages above it.
"""

from importlib.metadata import version

# One version for the whole product: the API, the MCP server, the console, the packages and the
# processor images move together (tests/test_version.py checks that they agree).
VERSION = version("sergo-api")
