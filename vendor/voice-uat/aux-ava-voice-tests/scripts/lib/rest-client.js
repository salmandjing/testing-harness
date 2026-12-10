'use strict';

const { registerSecret, scrubText } = require('./scrub');

function errorSummary(body) {
  if (!body) return '';
  if (typeof body === 'string') return scrubText(body).slice(0, 300);
  const candidate = typeof body.error === 'string' ? body.error : body.error?.message || body.message || body.code || '';
  return scrubText(String(candidate)).slice(0, 300);
}

function errorCode(body) {
  if (!body || typeof body !== 'object') return null;
  return body.code || body.error?.code || body.error?.type || null;
}

/**
 * JSON-over-HTTPS client shared by the tester vendors (xAI, OpenAI): bearer auth with a key that
 * is registered with the scrubber and never enumerable, GET retries with backoff, 429 retries
 * that honour retry-after, and errors whose text is scrubbed before it can reach output.
 */
class RestClient {
  constructor({ apiKey, baseUrl, fetchImpl = globalThis.fetch, timeoutMs = 30000, sleep, ErrorClass = Error, vendorLabel = 'API', credentialHint = '' } = {}) {
    if (!apiKey) throw new ErrorClass(`An ${vendorLabel} API key is required${credentialHint ? ` (${credentialHint})` : ''}.`);
    if (typeof fetchImpl !== 'function') throw new ErrorClass('Node.js 22 native fetch is required.');
    registerSecret(apiKey);
    this.baseUrl = String(baseUrl).replace(/\/+$/, '');
    this.fetch = fetchImpl;
    this.timeoutMs = timeoutMs;
    this.sleep = sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.ErrorClass = ErrorClass;
    Object.defineProperty(this, 'apiKey', { value: apiKey, enumerable: false });
  }

  async request(method, apiPath, { body, query, retries } = {}) {
    const upperMethod = method.toUpperCase();
    const url = new URL(apiPath, `${this.baseUrl}/`);
    for (const [key, value] of Object.entries(query || {})) {
      if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, String(value));
    }
    const maxRetries = retries ?? (upperMethod === 'GET' ? 3 : 1);
    for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
      let response;
      try {
        response = await this.fetch(url, {
          method: upperMethod,
          headers: {
            Authorization: `Bearer ${this.apiKey}`,
            Accept: 'application/json',
            ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
          },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: AbortSignal.timeout(this.timeoutMs),
        });
      } catch (error) {
        if (upperMethod === 'GET' && attempt < maxRetries) {
          await this.sleep(Math.min(1000 * 2 ** attempt, 5000));
          continue;
        }
        throw new this.ErrorClass(`${upperMethod} ${apiPath} failed before a response arrived (${error?.name || 'NetworkError'}).`);
      }
      const text = await response.text();
      let parsed = null;
      if (text) {
        try {
          parsed = JSON.parse(text);
        } catch {
          parsed = text;
        }
      }
      if (response.ok) return { status: response.status, body: parsed, headers: response.headers };
      const retryable = response.status === 429 || (upperMethod === 'GET' && response.status >= 500);
      if (retryable && attempt < maxRetries) {
        const retryAfter = Number(response.headers.get('retry-after'));
        await this.sleep(Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter * 1000 : Math.min(1000 * 2 ** attempt, 5000));
        continue;
      }
      throw new this.ErrorClass(`${upperMethod} ${apiPath} returned HTTP ${response.status}${errorSummary(parsed) ? `: ${errorSummary(parsed)}` : ''}`, {
        status: response.status,
        code: errorCode(parsed),
      });
    }
    throw new this.ErrorClass(`${upperMethod} ${apiPath} exhausted retries.`);
  }
}

module.exports = { RestClient, errorCode, errorSummary };
