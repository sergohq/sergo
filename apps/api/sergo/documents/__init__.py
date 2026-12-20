"""Documents and folders: what the routes and the MCP surface both do with them.

Nothing here knows about HTTP. A route opens the transaction, calls in, and shapes the response;
the MCP tools call the same functions, so a key's scope applies the same way on both.
"""
