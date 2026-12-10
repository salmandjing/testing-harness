"""What an OAuth client must be allowed to do for the org reads to work.

- `table`: the stored answer (`table.json`): each tool's Genesys operations, and for each
  operation the permissions Genesys's public API description states for it.
- `grants`: what a client holds, read from its own authorization subject, and what is missing
  for a set of tools.
"""
