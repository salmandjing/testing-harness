---
name: gc-call-routing
compatibility: Node.js 22+, AVA harness in Cursor MCP (or --credentials env).
description: Manages Genesys Cloud voice call routing - maps inbound DIDs (phone numbers) to inbound call flows via Call Routes (Architect IVRs), DID inventory and conflict detection, schedule groups, routing health checks, and telephony read-only context. Use when the user mentions call routes, DID routing, inbound numbers, IVR hours, or which number points to which flow.
---

# Genesys Cloud call routing

Resolve `<SkillDir>` as this skill directory. CLI:

```shell
node "<SkillDir>/scripts/gc-call-routing.js" <command> [options]
```

**Scope:** voice **Call Routing > Call Routes** (Architect IVRs + `dnis`), DID listing/ownership,
schedule groups for open/closed flows. **Not** flow canvas editing ([gc-architect](../gc-architect/SKILL.md))
or SMS/messaging numbers ([gc-messaging](../gc-messaging/SKILL.md)). Telephony configuration (SIP trunks,
sites, number plans, outbound routes, Edges, phones, DID pools) is [gc-telephony](../gc-telephony/SKILL.md);
the Context commands here are read-only.

## Start here (every conversation)

1. `harness-entries` when several AVA entries exist.
2. `whoami --mcp-server "<entry>"` → confirm org with the user.
3. Pin `--mcp-server "<entry>" --expect-org <orgId>` on **every** later command.

Reads [SAFETY.md](references/SAFETY.md) before any write. OpenAPI subset:
`references/openapi/call-routing.openapi.json` ([NOTICE.md](NOTICE.md)).

## Commands (agent-facing)

| Intent | Command |
| --- | --- |
| Org | `whoami`, `harness-entries`, `spec-info` |
| Discover | `list-routes`, `routing-map`, `who-routes --number +E164`, `list-dids`, `doctor` |
| Route DID | `route-number --number +E164 --flow <name\|id> [--route …] [--closed-flow …] [--schedule-group …]` |
| Unroute | `unroute-number --number +E164` |
| CRUD | `get-route`, `create-route`, `update-route`, `delete-route`, `export-route`, `import-route`, `clone-route` |
| Rollback | `restore --backup <file>` |
| Schedules | `list-schedules`, `get/create/update/delete-schedule`, `list/get/create/update/delete-schedule-group`, `schedule-open-now`, `list/get/create/update/delete-emergency-group` |
| Context | `list-sites`, `list-outbound-routes`, `list-trunks` |
| Escape | `invoke --operation-id <allowlisted>` |

Writes are **dry-run** until `--confirm-apply` (plus `--confirm-delete` / `--confirm-high-impact`
when the plan says so). Backups land in `./gc-call-routing-backups` unless `--backup-dir` is set.

## Workflow patterns

**Inspect before change:** `who-routes` → `routing-map` (filtered) → dry-run `route-number`.

**Move a number:** dry-run `route-number` (shows conflicts) → apply with confirmations →
`who-routes` read-back.

**Health:** `doctor` for duplicate DNIS, empty routes, wrong flow types, unpublished flows.

## Tests

```bash
node "<SkillDir>/tests/run-tests.js"
node "<SkillDir>/scripts/live-verify-readonly.js" "<harness entry>"
```

The harness entry can also come from the `GCR_MCP_SERVER` environment variable instead of
the argument.

## References

- [API_REFERENCE.md](references/API_REFERENCE.md)
- [SAFETY.md](references/SAFETY.md)
