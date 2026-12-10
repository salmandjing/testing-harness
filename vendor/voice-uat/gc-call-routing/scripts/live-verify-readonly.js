#!/usr/bin/env node
'use strict';

const cli = require('./gc-call-routing');

async function main() {
  const mcpServer = process.env.GCR_MCP_SERVER || process.argv[2];
  if (!mcpServer) {
    process.stderr.write('Usage: node live-verify-readonly.js "<harness entry>"   (or set GCR_MCP_SERVER)\n');
    process.exit(1);
  }
  const who = await cli.runCommand('whoami', { 'mcp-server': mcpServer });
  const opts = { 'mcp-server': mcpServer, 'expect-org': who.org.id };
  const routes = await cli.runCommand('list-routes', { ...opts, 'page-size': '5' });
  const doctor = await cli.runCommand('doctor', opts);
  const map = await cli.runCommand('routing-map', opts);
  const sampleNumber = map.routes?.[0]?.dnis?.[0] || null;
  let whoRoutes = null;
  if (sampleNumber) {
    whoRoutes = await cli.runCommand('who-routes', { ...opts, number: sampleNumber });
  }
  const summary = {
    ok: true,
    orgId: who.org.id,
    orgName: who.org.name,
    region: who.region,
    routeListTruncated: routes.truncated,
    routeSampleCount: routes.routes?.length ?? 0,
    routingMapRows: map.total,
    doctorSummary: doctor.summary,
    sampleWhoRoutes: whoRoutes
      ? { number: whoRoutes.number, routeName: whoRoutes.owner?.route?.name || whoRoutes.ivrReferences?.[0]?.ivrName || null }
      : null,
  };
  process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
}

main().catch((error) => {
  process.stderr.write(`Live verify failed: ${error.message}\n`);
  process.exit(1);
});
