"""What voice testing asks of the OAuth client, for check_voice_access.

`voice_table.json` has the same shape as `table.json`, for three parts of voice testing rather
than for this tool's own reads: setting the test line up, a voice test and its judging, and
turning the line off. Its operations are the requests the bundled voice CLI sends (an inventory
of vendor/voice-uat, 2026-12-11), each with the permissions the OpenAPI files bundled with it
state; one they state nothing for is "stated": false, and nothing is claimed for it. Read with
`table.load(FILE)` and checked with `grants.check`, so a permission held only in another division
is found the same way as for the Monitor."""

from __future__ import annotations

from pathlib import Path

FILE = Path(__file__).with_name("voice_table.json")
SETUP, TEST, CLEANUP = "voice setup", "voice test", "voice cleanup"
PARTS = (SETUP, TEST, CLEANUP)
