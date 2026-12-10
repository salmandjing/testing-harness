'use strict';

// Archy job runners: export a flow to YAML, import (create/update + publish)
// a flow from YAML, and the signed-URL file transfers that go with them.
// Signed URLs and their headers never leave this module; callers get ids,
// statuses, sanitized messages, and file bytes.

const { sanitizedText } = require('./genesys-client');
const { planOnly, pollUntil, readOperation, secretsOf, sendPlanned, sha256 } = require('./engine');

const TERMINAL_JOB_STATES = new Set(['Success', 'Failure']);
const MAX_EXPORT_BYTES = 50 * 1024 * 1024;
const ZIP_MAGIC = Buffer.from([0x50, 0x4b, 0x03, 0x04]);

/** Keep message text and error codes; drop request/response bodies and URLs. */
function jobMessages(messages, secrets = []) {
  return (messages || []).slice(0, 200).map((message) => ({
    type: message?.type || null,
    text: sanitizedText(message?.text || '', secrets),
    details: (message?.details || []).slice(0, 10).map((detail) => ({
      type: detail?.type || null,
      statusCode: detail?.statusCode ?? null,
      statusMessage: detail?.statusMessage ? sanitizedText(detail.statusMessage, secrets) : null,
      errorCode: detail?.errorCode || null,
      errorMessage: detail?.errorMessage ? sanitizedText(detail.errorMessage, secrets) : null,
      correlationId: detail?.correlationId || null,
    })),
  }));
}

function messageCounts(messages) {
  const counts = { error: 0, warning: 0, other: 0 };
  for (const message of messages || []) {
    if (message.type === 'Error') counts.error += 1;
    else if (message.type === 'Warning') counts.warning += 1;
    else counts.other += 1;
  }
  return counts;
}

function flowReference(flow, version) {
  const reference = flow.id ? { id: flow.id } : { name: flow.name, type: String(flow.type).toUpperCase() };
  if (version !== undefined && version !== null && version !== '') reference.version = String(version);
  return reference;
}

/**
 * Export one flow through an Archy export job. Read-only: the export job is a
 * POST but changes nothing. Returns the file bytes on success.
 */
async function exportFlow(spec, context, { flow, version, exportType = 'Yaml', timeoutMs = 120000 }) {
  const body = { flows: [{ flow: flowReference(flow, version), exportType }] };
  const registered = await readOperation(spec, context, 'postFlowsExportJobs', { body });
  const jobId = registered?.id;
  if (!jobId) throw new Error('The export job registration returned no job id.');
  const polled = await pollUntil(
    context,
    () => readOperation(spec, context, 'getFlowsExportJob', { pathParams: { jobId }, query: { expand: 'messages' } }),
    (job) => TERMINAL_JOB_STATES.has(job?.status),
    { timeoutMs },
  );
  const job = polled.value || {};
  const messages = jobMessages(job.messages, secretsOf(context));
  const outcome = { jobId, status: job.status || null, command: job.command || null, timedOut: polled.timedOut, messages };
  if (polled.timedOut || job.status !== 'Success' || !job.downloadUrl) return { ok: false, ...outcome };
  const downloaded = await context.client.transfer('GET', job.downloadUrl, { maxBytes: MAX_EXPORT_BYTES });
  const zipped = downloaded.buffer.subarray(0, 4).equals(ZIP_MAGIC);
  return {
    ok: true,
    ...outcome,
    buffer: downloaded.buffer,
    bytes: downloaded.buffer.length,
    sha256: sha256(downloaded.buffer),
    format: zipped ? 'zip' : exportType === 'Yaml' ? 'yaml' : exportType === 'FlowInfoSpec' ? 'flowinfospec' : 'architect',
  };
}

/**
 * Plan an Archy import job. Returns { plan, missing, request } without
 * sending anything; importFlow sends it once confirmations are satisfied.
 */
function planImport(spec, context, { createStubs = false, flags, extra }) {
  const body = createStubs ? { createStubs: true } : {};
  return planOnly(spec, context, 'postFlowsJobs', { body }, flags, extra);
}

/**
 * Run a planned import: register the job, PUT the YAML to the signed URL with
 * the returned headers, then poll until the job succeeds or fails. The job
 * creates the flow if needed, saves, checks in, and publishes it.
 */
async function importFlow(spec, context, request, yamlText, { timeoutMs = 300000 } = {}) {
  const registered = await sendPlanned(context, request);
  const jobId = registered?.id;
  if (!jobId || !registered?.presignedUrl) throw new Error('The Archy job registration returned no job id or upload URL.');
  context.client.addSecret(registered.presignedUrl);
  const headers = { ...(registered.headers || {}) };
  await context.client.transfer('PUT', registered.presignedUrl, { headers, body: Buffer.from(yamlText, 'utf8') });
  const polled = await pollUntil(
    context,
    () => readOperation(spec, context, 'getFlowsJob', { pathParams: { jobId }, query: { expand: 'messages' } }),
    (job) => TERMINAL_JOB_STATES.has(job?.status),
    { timeoutMs, intervalMs: 3000 },
  );
  const job = polled.value || {};
  const messages = jobMessages(job.messages, secretsOf(context));
  return {
    ok: !polled.timedOut && job.status === 'Success',
    jobId,
    status: job.status || null,
    command: job.command || null,
    timedOut: polled.timedOut,
    flow: job.flow ? { id: job.flow.id || null, name: job.flow.name || null } : null,
    messageCounts: messageCounts(messages),
    messages,
  };
}

async function validateFlow(spec, context, { flow, version, timeoutMs = 120000 }) {
  const body = { flows: [{ flow: flowReference(flow, version) }] };
  const registered = await readOperation(spec, context, 'postFlowsValidateJobs', { body });
  const jobId = registered?.id;
  if (!jobId) throw new Error('The validate job registration returned no job id.');
  const polled = await pollUntil(
    context,
    () => readOperation(spec, context, 'getFlowsValidateJob', { pathParams: { jobId }, query: { expand: 'messages' } }),
    (job) => TERMINAL_JOB_STATES.has(job?.status),
    { timeoutMs },
  );
  const job = polled.value || {};
  const messages = jobMessages(job.messages, secretsOf(context));
  return {
    ok: !polled.timedOut && job.status === 'Success',
    jobId,
    status: job.status || null,
    command: job.command || null,
    timedOut: polled.timedOut,
    messageCounts: messageCounts(messages),
    messages,
  };
}

async function readJob(spec, context, kind, jobId) {
  const operationId = kind === 'export' ? 'getFlowsExportJob' : kind === 'validate' ? 'getFlowsValidateJob' : 'getFlowsJob';
  const job = await readOperation(spec, context, operationId, { pathParams: { jobId }, query: { expand: 'messages' } });
  const messages = jobMessages(job?.messages, secretsOf(context));
  return {
    jobId: job?.id || jobId,
    kind,
    status: job?.status || null,
    command: job?.command || null,
    flow: job?.flow ? { id: job.flow.id || null, name: job.flow.name || null } : null,
    downloadReady: kind === 'export' ? Boolean(job?.downloadUrl) : undefined,
    messageCounts: messageCounts(messages),
    messages,
  };
}

module.exports = {
  MAX_EXPORT_BYTES,
  TERMINAL_JOB_STATES,
  exportFlow,
  flowReference,
  importFlow,
  jobMessages,
  messageCounts,
  planImport,
  readJob,
  validateFlow,
};
