# Upstream API definition notice

`references/openapi/conversation-schemas.openapi.json` is derived from the Genesys Cloud
`PureCloud Platform API` Swagger 2.0 definition.

Canonical source:

https://api.mypurecloud.com/api/v2/docs/swagger

The upstream document identifies its license as `UNLICENSED` and links to:

https://help.genesys.cloud/articles/terms-and-conditions/

The subset is retained locally to support schema-aware operation planning and validation.
No different license is asserted for the upstream definition or the derived subset.

`references/openapi/supplement.json` describes two operations that Genesys lists as Unstable
in its API explorer but does not publish in the definition above. Their shapes were recorded
from live calls against a Genesys-owned demo org and contain no customer data. Until
2026-11-23 it also carried the record search criteria; the public definition now publishes
them, and the refresh always prefers a public definition over the supplement.
