#!/usr/bin/env node
'use strict';

// gc-telephony: Genesys Cloud telephony administration through the official
// Platform API - sites, number plans, outbound routes, Edges, trunks (BYOC
// Cloud and Premises SIP), phones, stations, DIDs, extensions, locations,
// voicemail, greetings, fraud prefixes, disaster recovery and SIP traces.

const {
  ApiError,
  createContext,
  flagsFrom,
  getActiveContext,
  parseArgs,
  resolveIdentity,
  secretsOf,
} = require('./lib/engine');
const { loadSubset } = require('./lib/openapi-operations');
const { listHarnessEntries } = require('./lib/mcp-credentials');
const { redactOutput, scrubText } = require('./lib/secrets');
const { sanitizedText } = require('./lib/genesys-client');
const { expandSecretAliases } = require('./lib/trunks');
const generic = require('./lib/generic');
const trunk = require('./lib/trunk-commands');
const work = require('./lib/workflows');

const HELP = `gc-telephony - Genesys Cloud telephony through the Platform API

Every network command reads the org first. Confirm it, then pin it:
  harness-entries                         List AVA harness entries in mcp.json (names only)
  whoami [--mcp-server "<entry>"]         Show the org the credentials reach
  Add --mcp-server "<entry>" --expect-org <orgId> to every later network command.
  --credentials env reads GENESYS_CLOUD_CLIENT_ID / _SECRET / _REGION from the environment.

Writes are dry runs that print the plan until --confirm-apply. Deletes also need
--confirm-delete; Edge, site, routing, trunk and DR changes need --confirm-high-impact.

Offline:
  resources                               Resource catalog (keys for --resource)
  describe --resource <key>               Operations, filters, checks and notes for a resource
  endpoints                               Every bundled operation, grouped, with safety class
  spec-info --operation <operationId>     Parameters and body schema of one operation

Generic resource verbs (any key from "resources"):
  list     --resource <key> [--<filter> v] [--all] [--page-size n] [--raw]
  get      --resource <key> --id <id> [--expand x]
  search   --resource site|trunk-base|trunk|location --body search.json
  template --resource trunk-base|phone-base --metabase-id <id> | phone --phone-base-id <id> [--out f]
  create   --resource <key> --body file.json [--set path=json] [--secret-env path=ENV]
  update   --resource <key> --id <id> [--body partial.json] [--set path=json] [--unset path] [--replace]
  patch    --resource <key> --id <id> --body partial.json
  delete   --resource <key> --id <id> [--force] [--skip-dependency-scan]
  invoke   --operation <operationId> [--path-param k=v] [--set-query k=v] [--body f]
  Parent ids use --site-id, --edge-id, --edge-group-id, --user-id, --group-id as "describe" shows.

SIP trunks to carriers, SBCs and other phone systems:
  trunk-types                             Trunk metabases (BYOC carrier, BYOC PBX, premises SIP, ...)
  trunk-properties --profile byoc-carrier|byoc-pbx|premises-sip | --metabase-id <id>
                   | --trunk-base-id <id> [--search text] [--all]
                                          Every configurable setting: key, type, allowed values,
                                          default, friendly option
  sip-trunk-create --profile <p> --name <n> [friendly options] [--body extra.json]
                   [--inbound-site-id <id>] [--site-id <id>]
                   [--secret-env digest-username=ENV --secret-env digest-password=ENV]
                   [--secret-env inbound-digest-username=ENV --secret-env inbound-digest-password=ENV]
  sip-trunk-update --id <trunkBaseId> [friendly options] [--set properties.<key>.value.instance=json]
  Friendly options: --trunk-enabled true|false --transport UDP|TCP|TLS
    --sip-server host[:port] (repeat) --allow-ip ip/cidr (repeat)
    --termination-id <id>
    --digest-realm <realm>                Outbound: answer the far end's 401/407 (digest-username/password)
    --inbound-digest true|false --inbound-digest-realm <realm> --inbound-digest-algorithm SHA-256
    --inbound-digest-methods INVITE,BYE   Inbound: Genesys challenges these far-end methods
                                          (inbound-digest-username/password)
    --calling-name <n> --calling-name-override "<value from trunk-properties>"
    --calling-address <e164|sip-uri> --calling-address-override "<value>"
    --omit-plus-called true|false --omit-plus-calling true|false --codec audio/opus (repeat)
    --max-dial-timeout <n> --dscp <0-63> --disconnect-idle-rtp true|false --allow-custom
  Every other setting (TLS method/ciphers, SRTP, DTMF, Diversion/PAI, Release Link
  Transfer, DNIS replacement, recording, ...) is set with
  --set "properties.<key>.value.instance=<json>"; find keys with trunk-properties --search.
  trunk-assign   --trunk-base-id <id> --edge-id <id> --interface-id <id> [--family 2|23]
  trunk-unassign --trunk-base-id <id> --edge-id <id> --interface-id <id>
                                          Premises: bind the trunk to an Edge logical interface
  sip-route --site-id <id> --trunk-base-id <id> --classification <name>
            (--regex <re> [--normalized-format <fmt>] | --number-range a-b | --e164-range a-b
             | --digit-length n-m) [--plan-name n] [--priority n]
            [--route-name n] [--distribution SEQUENTIAL|RANDOM] [--add-to-route] [--route-disabled]
            --test-number <n> (repeat) [--country-code +NN]
                                          Number plan + outbound route so dialed numbers reach the trunk
  dial-trace --site-id <id> --number <dialed> [--country-code +NN] [--fraud-check]
                                          Which plan, classification, route and trunk a number takes;
                                          --country-code (the site country) evaluates the
                                          inter/intra country code plans most sites use
  trunk-doctor --trunk-base-id <id>       End-to-end health: config, digest, instances, OPTIONS,
                                          REGISTER, metrics, routes, number plans, TLS
  trunk-status [--trunk-base-id <id>] [--edge-id <id>] [--trunk-type EXTERNAL|PHONE|EDGE]

SIP troubleshooting (raw SIP and PCAP go to files only):
  sip-search   --date-start <iso> --date-end <iso> (--conversation-id|--call-id|--to-user|--from-user)
  sip-download --date-start --date-end <filters> --out trace.pcap [--wait] | --download-id <id> --out f
  sip-message  --conversation-id <id> --out message.txt
  sip-headers  --conversation-id <id> --header Reason --header User-Agent [--out f]

Org health:
  overview                                Counts, Edge and trunk status, settings, media regions
  doctor                                  Offline Edges, down trunks, phones offline, sites without
                                          a location, empty routes, pool overlaps, expiring CAs

Edges:
  edge-service  --edge-id <id> --in-service true|false [--drain-seconds n]
  edge-reboot   --edge-id <id> [--drain-seconds n]
  edge-unpair   --edge-id <id>
  edge-software --edge-id <id> (--latest | --version-id <id>) [--execute-start iso --execute-stop iso]
  edge-software-cancel --edge-id <id>
  edge-diagnostic --edge-id <id> --kind ping|nslookup|route|tracepath --host <host> [--wait]
  edge-logs     --edge-id <id> [--path p --query q --recurse true] | --job-id <id> [--file-id <id>...]
  edge-offline-config --edge-id <id> --body network.json --out edge-config.bin
  setup-package --edge-id <id> --out setup.json   Virtual Edge pairing package (file only)

Phones and stations:
  phone-reboot  --id <phoneId> | --phone-id <id>... | --site-id <id>
  webrtc-phone  --user-id <id> --site-id <id> [--phone-base-id <id>] [--name n] [--force]
  station-associate --user-id <id> --station-id <id>
  station-default   --user-id <id> --station-id <id>
  station-clear     --user-id <id> --which associated|default
  station-disassociate --station-id <id>
  forwarding --user-id <id> [--enable|--disable] [--to +E164] [--to-station <id>]
             [--voicemail PURECLOUD|LASTCALL|NONE]

Numbers:
  number-lookup --number <+E164|extension> [--fraud-check]
                                          Pool, assignment and owner (call route, user, group)
  prefixes-bulk --body prefixes.json      Fraud allow/block prefixes
  prefix-simulate --number <+E164>        Would this call be blocked as fraud?

Disaster recovery (org links and number routing):
  org-link-create  --target-org-id <id> --target-region <region>
  org-link-approve --requesting-org-id <id> --approve true|false
  org-link-delete  --target-org-id <id>
  dr-route     --body routing.json         [{"organizationId","numberId","targetRegion"}]
  dr-route-all --source-org-id <id> --switch-org-id <id> --target-region <region>
  dr-reset     --org-id <id>

Ownership: call routes (DID -> flow), schedules and emergency groups live in
gc-call-routing; user extension and phone number assignment in gc-user-management;
SMS numbers in gc-messaging; flows in gc-architect.
`;

const OFFLINE = {
  endpoints: (spec) => generic.commandEndpoints(spec),
  resources: () => generic.commandResources(),
  describe: (spec, options) => generic.commandDescribe(spec, options),
  'spec-info': (spec, options) => generic.commandSpecInfo(spec, options),
};

async function commandWhoami(spec, context) {
  const identity = context.identity;
  return {
    ok: true,
    dryRun: false,
    identity,
    confirmation: `Credentials reach "${identity.org.name}" (${identity.org.id}) in ${identity.region}. Proceed with this org?`,
    next: `--mcp-server ${JSON.stringify(context.credentialSource)} --expect-org ${identity.org.id}`,
  };
}

const NETWORK = {
  whoami: (spec, context) => commandWhoami(spec, context),

  list: (spec, context, options) => generic.commandList(spec, context, options),
  get: (spec, context, options) => generic.commandGet(spec, context, options),
  search: (spec, context, options) => generic.commandSearch(spec, context, options),
  template: (spec, context, options) => generic.commandTemplate(spec, context, options),
  create: (spec, context, options, flags) => generic.commandCreate(spec, context, options, flags),
  update: (spec, context, options, flags) => generic.commandUpdate(spec, context, options, flags),
  patch: (spec, context, options, flags) => generic.commandPatch(spec, context, options, flags),
  delete: (spec, context, options, flags) => generic.commandDelete(spec, context, options, flags),
  invoke: (spec, context, options, flags) => generic.commandInvoke(spec, context, options, flags),

  'trunk-types': (spec, context, options) => trunk.commandTrunkTypes(spec, context, options),
  'trunk-properties': (spec, context, options) => trunk.commandTrunkProperties(spec, context, options),
  'sip-trunk-create': (spec, context, options, flags) => trunk.commandSipTrunkCreate(spec, context, options, flags),
  'sip-trunk-update': (spec, context, options, flags) => trunk.commandSipTrunkUpdate(spec, context, options, flags),
  'trunk-assign': (spec, context, options, flags) => trunk.commandTrunkAssign(spec, context, options, flags),
  'trunk-unassign': (spec, context, options, flags) => trunk.commandTrunkUnassign(spec, context, options, flags),
  'sip-route': (spec, context, options, flags) => trunk.commandSipRoute(spec, context, options, flags),
  'dial-trace': (spec, context, options) => trunk.commandDialTrace(spec, context, options),
  'trunk-doctor': (spec, context, options) => trunk.commandTrunkDoctor(spec, context, options),
  'trunk-status': (spec, context, options) => trunk.commandTrunkStatus(spec, context, options),

  'sip-search': (spec, context, options) => work.commandSipSearch(spec, context, options),
  'sip-download': (spec, context, options, flags) => work.commandSipDownload(spec, context, options, flags),
  'sip-message': (spec, context, options) => work.commandSipMessage(spec, context, options),
  'sip-headers': (spec, context, options) => work.commandSipHeaders(spec, context, options),

  overview: (spec, context) => work.commandOverview(spec, context),
  doctor: (spec, context) => work.commandDoctor(spec, context),

  'edge-service': (spec, context, options, flags) => work.commandEdgeService(spec, context, options, flags),
  'edge-reboot': (spec, context, options, flags) => work.commandEdgeReboot(spec, context, options, flags),
  'edge-unpair': (spec, context, options, flags) => work.commandEdgeUnpair(spec, context, options, flags),
  'edge-software': (spec, context, options, flags) => work.commandEdgeSoftware(spec, context, options, flags),
  'edge-software-cancel': (spec, context, options, flags) => work.commandEdgeSoftwareCancel(spec, context, options, flags),
  'edge-diagnostic': (spec, context, options, flags) => work.commandEdgeDiagnostic(spec, context, options, flags),
  'edge-logs': (spec, context, options, flags) => work.commandEdgeLogs(spec, context, options, flags),
  'edge-offline-config': (spec, context, options, flags) => work.commandEdgeOfflineConfig(spec, context, options, flags),
  'setup-package': (spec, context, options) => work.commandSetupPackage(spec, context, options),

  'phone-reboot': (spec, context, options, flags) => work.commandPhoneReboot(spec, context, options, flags),
  'webrtc-phone': (spec, context, options, flags) => work.commandWebRtcPhone(spec, context, options, flags),
  'station-associate': (spec, context, options, flags) => work.commandStation(spec, context, options, flags, 'associate'),
  'station-default': (spec, context, options, flags) => work.commandStation(spec, context, options, flags, 'default'),
  'station-clear': (spec, context, options, flags) => work.commandStation(spec, context, options, flags, 'clear'),
  'station-disassociate': (spec, context, options, flags) => work.commandStation(spec, context, options, flags, 'disassociate'),
  forwarding: (spec, context, options, flags) => work.commandForwarding(spec, context, options, flags),

  'number-lookup': (spec, context, options) => work.commandNumberLookup(spec, context, options),
  'prefixes-bulk': (spec, context, options, flags) => work.commandPrefixesBulk(spec, context, options, flags),
  'prefix-simulate': (spec, context, options) => work.commandPrefixSimulate(spec, context, options),

  'org-link-create': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'link-create'),
  'org-link-approve': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'link-approve'),
  'org-link-delete': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'link-delete'),
  'dr-route': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'route'),
  'dr-route-all': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'route-all'),
  'dr-reset': (spec, context, options, flags) => work.commandDisasterRecovery(spec, context, options, flags, 'reset'),
};

function normalizeOptions(options) {
  if (options['secret-env'] !== undefined) {
    const list = Array.isArray(options['secret-env']) ? options['secret-env'] : [options['secret-env']];
    options['secret-env'] = expandSecretAliases(list);
  }
  return options;
}

async function runCommand(command, options = {}, dependencies = {}) {
  if (!command || ['help', '--help', '-h'].includes(command) || options.help) return { text: HELP };
  if (command === 'harness-entries') return { ok: true, dryRun: false, ...listHarnessEntries({ configPath: options['mcp-config'] }) };
  const spec = dependencies.spec || loadSubset(options.spec);
  if (OFFLINE[command]) return OFFLINE[command](spec, options);
  const handler = NETWORK[command];
  if (!handler) throw new Error(`Unknown command: ${String(command).slice(0, 40)}. Run "help".`);
  normalizeOptions(options);

  const context = createContext(options, dependencies);
  context.identity = await resolveIdentity(spec, context, options);
  if (command === 'whoami') return handler(spec, context, options);
  if (!options['expect-org']) throw new Error('Confirm the org first with whoami, then pass --expect-org <orgId> to every network command.');
  return handler(spec, context, options, flagsFrom(options));
}

function finalText(result) {
  if (result?.text !== undefined) return scrubText(String(result.text));
  return scrubText(JSON.stringify(redactOutput(result), null, 2));
}

function errorOutput(error) {
  const context = getActiveContext();
  return {
    ok: false,
    error: error instanceof ApiError
      ? error.toJSON()
      : {
        name: error?.name || 'Error',
        message: sanitizedText(String(error?.message || error), secretsOf(context)),
        problems: Array.isArray(error?.problems) ? error.problems : undefined,
      },
  };
}

async function main(argv = process.argv.slice(2)) {
  try {
    const { command, options } = parseArgs(argv);
    const result = await runCommand(command, options);
    process.stdout.write(`${finalText(result)}\n`);
    if (result?.ok === false) process.exitCode = 1;
  } catch (error) {
    process.stderr.write(`${finalText(errorOutput(error))}\n`);
    process.exitCode = 1;
  }
}

if (require.main === module) main();

module.exports = {
  HELP,
  NETWORK,
  OFFLINE,
  errorOutput,
  finalText,
  normalizeOptions,
  runCommand,
};
