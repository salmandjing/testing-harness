---
name: gc-telephony
compatibility: Node.js 22+, AVA harness in Cursor MCP (or --credentials env).
description: Manages Genesys Cloud telephony end to end through the official Platform API - SIP trunks to carriers, SBCs and other phone systems (BYOC Cloud carrier and PBX, BYOC Premises external SIP) with settings discovery, digest credentials from the environment, Edge interface assignment, number plans and outbound routes, dial tracing and trunk health checks; sites, Edges, Edge groups, logical interfaces, software updates and network diagnostics; phones, phone and line base settings, WebRTC phones, stations, call forwarding; DID and extension pools; locations and E911 addresses; voicemail policies and greetings; certificate authorities; fraud prefixes; disaster recovery number routing; SIP traces and PCAP. Use when the user mentions telephony, trunks, SIP, BYOC, PBX, SBC, carrier, tie line, Edge, site, number plan, outbound route, phone, WebRTC phone, station, DID pool, extension, call forwarding, voicemail, greeting, E911, location, or SIP trace.
---

# Genesys Cloud telephony

Resolve `<SkillDir>` as this skill directory. CLI:

```shell
node "<SkillDir>/scripts/gc-telephony.js" <command> [options]
```

Run `help` for every command. `resources` lists the resource catalog and
`describe --resource <key>` shows a resource's operations, filters, checks and notes.

## Start with the org

Before every live operation:

1. Run `harness-entries`.
2. If the user has not already selected and confirmed an org in this conversation, ask
   which entry to use.
3. Run `whoami --mcp-server "<entry>"`, show the org name, ID and region, and ask the
   user to confirm.
4. Add `--mcp-server "<entry>" --expect-org <orgId>` (shown below as `<org flags>`) to
   every later network command. The CLI refuses network commands without
   `--expect-org` and stops if the credentials reach another org.

Never infer the org from the workspace and never write before the org is confirmed.
Do not read `mcp.json`: the reviewed credential helper resolves credentials inside the
child process and prints none of them.

## Ownership boundary

- **gc-telephony owns:** sites, number plans, outbound routes, site connections, Edges
  and Edge groups, logical and physical interfaces, trunk base settings and trunks,
  phone and line base settings, phones, stations, DID and extension pools, locations,
  certificate authorities, call forwarding, voicemail policies and mailboxes, greetings,
  telephony settings, alertable presences, fraud prefixes, organization links and
  disaster recovery number routing, and SIP traces.
- **Elsewhere:** call routes (DID to flow), schedules and emergency groups live in
  [gc-call-routing](../gc-call-routing/SKILL.md). User records, and the extension or
  direct number on a user, live in
  [gc-user-management](../gc-user-management/SKILL.md). SMS numbers are in
  [gc-messaging](../gc-messaging/SKILL.md) and flows in
  [gc-architect](../gc-architect/SKILL.md). Users, groups and call routes are read
  here only to show who owns a number.

## SIP trunks to another phone system or carrier

Read [references/SIP_TRUNKS.md](references/SIP_TRUNKS.md) first. It covers trunk types,
the full inbound and outbound call path, every interop setting, dialing patterns,
firewall needs and a troubleshooting table. The workflow:

1. **Discover:** `trunk-types`, then
   `trunk-properties --profile byoc-carrier|byoc-pbx|premises-sip [--search text]`
   for every setting the trunk type has (key, type, allowed values, default, friendly
   option).
2. **Create:** `sip-trunk-create --profile <p> --name <n>` with friendly options
   (`--transport`, `--sip-server`, `--allow-ip`, `--termination-id`,
   `--inbound-site-id`, `--calling-address`, `--codec`, `--digest-realm`, ...). Any
   other key goes in `--set "properties.<key>.value.instance=<json>"`. Digest
   credentials come only from `--secret-env`, run under a secret-manager runner:
   `digest-username`/`digest-password` answer the far end's 401/407 (outbound), and
   `inbound-digest-username`/`inbound-digest-password` with `--inbound-digest true`,
   `--inbound-digest-methods` and `--inbound-digest-algorithm` make Genesys challenge
   the far end (inbound). Every value is validated against the live template (codec
   values are lowercase, such as `audio/pcmu`), and names and termination identifiers
   are checked for uniqueness.
3. **Premises only:** `trunk-assign --trunk-base-id --edge-id --interface-id`.
4. **Route numbers:** `sip-route --site-id --trunk-base-id --classification <name>`
   with one match (`--regex [--normalized-format]`, `--number-range`, `--e164-range`
   or `--digit-length`) and `--test-number` values. It writes the number plan and the
   outbound route, and refuses if a test number would be claimed by another plan. Most
   sites have National/International country-code plans that claim every E.164
   number: pass `--country-code <site calling code>` so they are evaluated, and give
   E.164 plans a lower `--priority` than them.
5. **Inbound numbers:** create a DID pool here, then map DIDs to flows with
   gc-call-routing.
6. **Verify:** `trunk-doctor --trunk-base-id` (config, outbound and inbound digest,
   instances, OPTIONS, REGISTER, metrics, routes and plans, TLS CAs) and
   `dial-trace --site-id --number [--country-code]`.
7. **Troubleshoot:** `trunk-status`, `sip-search` (safe ladder), and `sip-download` or
   `sip-message` (written to files only).

Change a trunk later with `sip-trunk-update --id <trunkBaseId>`, which takes the same
friendly options. It merges into the live trunk, sends its version, shows the diff and
reads back.

## Facts that shape every design

- **Trunk settings are property bags.** Each setting is
  `{type, enum, value: {default, instance}}`, and only `value.instance` is configured
  data. Keys vary by trunk type, so always discover them with `trunk-properties`.
- **Number plans are one list per site.** The API replaces the whole list. Plan
  create, update and delete (and `sip-route`) read the list, change one plan, keep
  every other plan's id and write the list back.
- **Outbound routes take EXTERNAL trunk bases only**, and one classification should
  belong to one route. `sip-route` refuses to steal a classification unless
  `--add-to-route`.
- **Premises trunks do nothing until assigned** to an Edge logical interface. BYOC
  Cloud trunks need no assignment, and the API may list no trunk instances for them,
  so `trunk-doctor`, `dial-trace` and `overview` treat an active, enabled BYOC Cloud
  trunk base as usable and report instance status as unavailable.
- **Every external trunk base is `trunkType: EXTERNAL`.** The trunk type (metabase
  id, `external_sip_pcv_byoc_carrier.json`, `external_sip_pcv_byoc_pbx.json`,
  `external_sip.json`) tells carrier, PBX and premises apart.
- **Reads may withhold stored credentials.** Updates only demand a complete digest
  set when the write touches it, and refuse to send back a masked placeholder.
- **Logical interface, Edge, site and number plan writes reconfigure live call
  handling.** They are high-impact.
- **Telephony deletes are often soft or asynchronous.** The read-back reports
  `state: deleted` instead of a 404.
- **Managed (Genesys-owned) sites, Edges and trunks are refused.**

## Resources and generic verbs

```shell
node scripts/gc-telephony.js resources
node scripts/gc-telephony.js describe --resource outbound-route
node scripts/gc-telephony.js list --resource phone --site-id <id> --all <org flags>
node scripts/gc-telephony.js get --resource site --id <id> <org flags>
node scripts/gc-telephony.js template --resource phone --phone-base-id <id> --out phone.json <org flags>
node scripts/gc-telephony.js create --resource extension-pool --body examples/extension-pool.json <org flags>
node scripts/gc-telephony.js update --resource site --id <id> --set "callerId=\"+13175550100\"" <org flags>
node scripts/gc-telephony.js delete --resource did-pool --id <id> <org flags>
```

- **update:** merges `--body` and `--set` onto the live record (or replaces it with
  `--replace`), validates against the pinned OpenAPI, sends the live version, shows a
  diff and is a no-op when nothing changed. It reads back and lists any change the API
  did not apply.
- **delete:** runs a dependency scan first. Examples: a trunk base used by trunks,
  routes or Edge groups; a site used by Edges, phones, outbound routes or other
  sites; a DID pool with assigned numbers. The scan is shown in the dry run, and applying is refused while
  references exist unless `--force` is given after the user has seen them.
- **Checks before writes:**
  - DID pools: E.164 format, overlaps and size.
  - Extension pools: digits and overlaps.
  - Certificates: PEM only, private keys refused.
  - Call forwarding: dialable targets.
  - Outbound routes: classifications exist and trunks are EXTERNAL.
  - Location emergency numbers: E.164.
- **invoke:** `--operation <id>` reaches any allowlisted operation, under the same
  confirmations, except the ones that return credentials or raw SIP.

## Edges, phones and stations

```shell
node scripts/gc-telephony.js overview <org flags>
node scripts/gc-telephony.js doctor <org flags>
node scripts/gc-telephony.js edge-service --edge-id <id> --in-service false --drain-seconds 600 <org flags>
node scripts/gc-telephony.js edge-software --edge-id <id> --latest --execute-start <iso> --execute-stop <iso> <org flags>
node scripts/gc-telephony.js edge-diagnostic --edge-id <id> --kind tracepath --host <host> --wait <org flags>
node scripts/gc-telephony.js setup-package --edge-id <id> --out setup.json <org flags>
node scripts/gc-telephony.js webrtc-phone --user-id <id> --site-id <id> <org flags>
node scripts/gc-telephony.js station-default --user-id <id> --station-id <id> <org flags>
node scripts/gc-telephony.js phone-reboot --site-id <id> <org flags>
node scripts/gc-telephony.js forwarding --user-id <id> --enable --to +13175550100 --voicemail PURECLOUD <org flags>
```

`setup-package` and `edge-offline-config` produce Edge pairing material. It is written
to the `--out` file and never printed; delete the file after use. Edge reboot, service
state, software updates and unpair are high-impact; unpair is also destructive.

## Numbers, voicemail, locations, DR

```shell
node scripts/gc-telephony.js number-lookup --number +13175550100 <org flags>
node scripts/gc-telephony.js create --resource did-pool --body examples/did-pool.json <org flags>
node scripts/gc-telephony.js update --resource voicemail-user-policy --user-id <id> --body examples/voicemail-user-policy.json <org flags>
node scripts/gc-telephony.js create --resource greeting --user-id <id> --body examples/greeting-tts.json <org flags>
node scripts/gc-telephony.js create --resource location --body examples/location.json <org flags>
node scripts/gc-telephony.js prefix-simulate --number +882100000000 <org flags>
node scripts/gc-telephony.js org-link-create --target-org-id <id> --target-region <region> <org flags>
```

- **Voicemail:** PINs are never written.
- **Locations:** check `addressVerified` with
  `get --resource location --id <id> --expand addressVerificationDetails` before
  relying on a location for emergency calls.
- **Disaster recovery routing:** `dr-route`, `dr-route-all` and `dr-reset` move which
  org answers numbers, so they are high-impact. Run them only on the user's explicit
  instruction.

## Confirmations

Every write prints a dry-run plan (method, path, body, org, safety class and reasons)
unless confirmed:

- any write: `--confirm-apply`
- any DELETE, unassign, unpair, `dr-route-all`, `dr-reset`: also `--confirm-delete`
- also `--confirm-high-impact` for:
  - sites, number plans, outbound routes, site connections;
  - Edges, logical interfaces, Edge groups;
  - trunk base update or delete, PBX passthrough, allow-all;
  - phone base settings, DID and extension pool update or delete;
  - certificate authorities, org telephony settings, voicemail org policy;
  - fraud prefixes, DR and org links, phone reboots;
  - more than 50 items in one call.

Do not add confirmation flags until the user has reviewed the plan and approved it with
`AskQuestion`. Read [references/SAFETY.md](references/SAFETY.md) before any live write
and [references/API_REFERENCE.md](references/API_REFERENCE.md) for payloads and
permissions. [references/ENDPOINTS.md](references/ENDPOINTS.md) lists every bundled
operation.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Trunk `sip-trunk-update` HTTP 400 `bad.request` (malformed syntax) | PUT body missing trunk `id`, or property bag not in `{ type, value: { default, instance } }` shape | Use current gc-telephony (merges GET, injects `id`, compacts properties in `propertiesForTrunkWrite`) |
| Trunk PUT 400 validation on `trunk_diagnostic_capture_endTime` | Default-only empty timestamp echoed as `instance: ""` | Omit default-only empty optional fields from the PUT properties map |
| Masked digest placeholders | GET withheld credentials | Re-supply with `--secret-env`; never send `****` back |

## Verification

After a change, read it back (`get`, `trunk-doctor`, `dial-trace`, `number-lookup`) and
report the org, the objects changed and the result. Report users and numbers by id or
display name. Do not paste SIP messages, PCAP content, customer numbers or other
personal data into summaries, files or commits.

## Tests

```shell
node "<SkillDir>/tests/run-tests.js"
node "<SkillDir>/scripts/refresh-openapi.js" --check
```

The tests run offline against a fixture client. The OpenAPI check fetches the current
public schema and reports drift; it does not touch an org.
