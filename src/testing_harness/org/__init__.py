"""The org reads: what the Monitor and the voice test read from a Genesys Cloud org, as plain
async functions behind one synchronous dispatcher (`dispatch.call(tool, args)`).

Everything here reads. Nothing in this package creates, changes or deletes anything in an org:
each request is a GET, except the AVA aggregates query, a POST that only reads.

- `config`: the region and the credentials, from the environment.
- `genesys`: the HTTP client, the token, and one small API class per family of reads.
- `tools`: each read's own logic, on those API classes (tests give them fakes).
- `wiring`: each tool as its caller names it, built from the environment.
- `dispatch`: the tools by name (`TOOLS`) and the one call that runs one (`call`).
- `permissions`: what an OAuth client must be allowed to do for each tool.
"""
