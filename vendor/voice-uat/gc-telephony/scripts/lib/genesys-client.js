'use strict';

class ApiError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = details.status || 0;
    this.code = details.code || null;
    this.contextId = details.contextId || null;
    this.details = details.details || null;
  }

  toJSON() {
    return {
      name: this.name,
      message: this.message,
      status: this.status,
      code: this.code,
      contextId: this.contextId,
      details: this.details,
    };
  }
}

// Signed URLs are bearer credentials for their object: the PCAP download
// (url), the hardware Edge offline configuration (downloadUrl) and greeting
// media. They are matched by exact key even though the generic rule treats
// *Url / *Uri as harmless references.
//
// Telephony adds its own: an Edge's pairingId and the setup package
// (auth-token, pairing-token, pairing-url, pairing-trust) let a device join
// the org; a user voicemail policy carries the mailbox pin; SIP trace records
// carry the digest auth user and string (auth, authUser), the Homer session
// (sid) and the raw SIP message (msg), which can include Authorization lines.
const SECRET_KEY = /token|secret|authorization|credential|password|api[-_]?key|private[-_]?key|cookie|signature/i;
const SECRET_KEY_EXACT = new Set([
  'pin',
  'pairingid',
  'pairing-url',
  'pairing-trust',
  'auth',
  'authuser',
  'sid',
  'msg',
  'presignedurl',
  'downloadurl',
  'downloaduri',
  'uploaduri',
  'uploadurl',
  'uploadheaders',
  'headers',
  'url',
  'mediauri',
]);
const REFERENCE_KEY = /(?:Id|Ids|Url|Uri)$/;
// Digest settings that sit beside the user names and passwords but are not
// secret: realms (domain names), the inbound authorization switch, algorithm
// and challenged methods. credentialSource names a harness entry.
const NOT_SECRET_EXACT = new Set([
  'trunk_sip_authentication_credentials_realm',
  'trunk_sip_authorization_enabled',
  'trunk_sip_authorization_realm',
  'trunk_sip_authorization_algorithm',
  'trunk_sip_authorization_methods_list',
  'credentialsource',
]);

function isSecretKey(key) {
  const text = String(key);
  if (NOT_SECRET_EXACT.has(text.toLowerCase())) return false;
  if (SECRET_KEY_EXACT.has(text.toLowerCase())) return true;
  return SECRET_KEY.test(text) && !REFERENCE_KEY.test(text);
}

function sanitizedText(value, secrets = []) {
  let output = String(value ?? '');
  for (const secret of secrets.filter(Boolean)) output = output.split(secret).join('[REDACTED]');
  return output
    .replace(/(authorization\s*[:=]\s*)(?:basic|bearer)\s+\S+/gi, '$1[REDACTED]')
    .replace(/(authorization\s*[:=]\s*)digest\s+[^\r\n"]+/gi, '$1[REDACTED]')
    .replace(/("(?:access_token|client_secret|password)"\s*:\s*")[^"]+(")/gi, '$1[REDACTED]$2')
    .replace(/(https:\/\/[^\s"']*[?&](?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|Signature|sig)=)[^\s"'&]+/gi, '$1[REDACTED]')
    .slice(0, 2000);
}

// Phone, trunk base and logical interface records nest their property bags
// (properties > key > value > instance > ...), so the depth cap is generous.
function sanitizedValue(value, secrets = [], depth = 0) {
  if (depth > 16) return '[TRUNCATED]';
  if (value === null || value === undefined) return value;
  if (typeof value === 'string') return sanitizedText(value, secrets);
  if (typeof value === 'number' || typeof value === 'boolean') return value;
  if (Array.isArray(value)) return value.slice(0, 200).map((item) => sanitizedValue(item, secrets, depth + 1));
  if (typeof value === 'object') {
    const output = {};
    for (const [key, child] of Object.entries(value).slice(0, 200)) {
      output[key] = isSecretKey(key) ? (child === null || child === undefined ? child : '[REDACTED]') : sanitizedValue(child, secrets, depth + 1);
    }
    return output;
  }
  return sanitizedText(value, secrets);
}

async function responseBody(response, secrets) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return sanitizedText(text, secrets);
  }
}

function errorFromResponse(response, body, operation, secrets) {
  const object = body && typeof body === 'object' && !Array.isArray(body) ? body : {};
  return new ApiError(sanitizedText(object.message ? `${operation}: ${object.message}` : `${operation} failed`, secrets), {
    status: response.status,
    code: object.code || null,
    contextId: object.contextId
      || response.headers.get('inin-correlation-id')
      || response.headers.get('x-correlation-id')
      || null,
    details: sanitizedValue({
      details: object.details,
      errors: object.errors,
      messageParams: object.messageParams,
      response: typeof body === 'string' ? body : undefined,
    }, secrets),
  });
}

const HEADER_NAME = /^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,128}$/;
const FORBIDDEN_TRANSFER_HEADERS = new Set(['authorization', 'host', 'cookie', 'content-length', 'transfer-encoding', 'connection']);
const MAX_TRANSFER_BYTES = 100 * 1024 * 1024;
const MAX_REDIRECTS = 3;

class GenesysClient {
  constructor({ region, clientId, clientSecret, fetchImpl = globalThis.fetch, sleep, timeoutMs = 30000 }) {
    if (!region?.apiBase || !region?.loginBase) throw new Error('A normalized Genesys region is required.');
    if (typeof fetchImpl !== 'function') throw new Error('Node.js 22 native fetch is required.');
    this.region = region;
    this.clientId = clientId;
    this.clientSecret = clientSecret;
    this.fetch = fetchImpl;
    this.sleep = sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.timeoutMs = timeoutMs;
    this.accessToken = null;
    this.expiresAt = 0;
    this.extraSecrets = [];
  }

  /** Register a caller-supplied secret so it is scrubbed from any output. */
  addSecret(value) {
    if (typeof value === 'string' && value !== '') this.extraSecrets.push(value);
  }

  get secrets() {
    return [this.clientId, this.clientSecret, this.accessToken, ...this.extraSecrets].filter(Boolean);
  }

  async authenticate(force = false) {
    if (!force && this.accessToken && Date.now() < this.expiresAt - 60000) return this.accessToken;
    const response = await this.fetch(`${this.region.loginBase}/oauth/token`, {
      method: 'POST',
      headers: {
        Authorization: `Basic ${Buffer.from(`${this.clientId}:${this.clientSecret}`).toString('base64')}`,
        Accept: 'application/json',
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: 'grant_type=client_credentials',
      signal: AbortSignal.timeout(this.timeoutMs),
    });
    const body = await responseBody(response, this.secrets);
    if (!response.ok) throw errorFromResponse(response, body, 'OAuth authentication', this.secrets);
    if (!body?.access_token) throw new ApiError('OAuth response did not contain an access token.');
    this.accessToken = body.access_token;
    this.expiresAt = Date.now() + (Number(body.expires_in) || 3600) * 1000;
    return this.accessToken;
  }

  async request(method, apiPath, options = {}) {
    const upperMethod = method.toUpperCase();
    if (!apiPath.startsWith('/api/v2/')) throw new Error(`Refusing non-Platform-API path: ${apiPath}`);
    const url = new URL(apiPath, `${this.region.apiBase}/`);
    for (const [key, raw] of Object.entries(options.query || {})) {
      if (raw === undefined || raw === null || raw === '') continue;
      // Filters such as id, divisionId and objectType are collectionFormat
      // "multi", so each value is repeated rather than comma-joined. The
      // operation builder pre-joins any csv-format parameter into a string.
      if (Array.isArray(raw)) {
        for (const item of raw) {
          if (item === undefined || item === null || item === '') continue;
          url.searchParams.append(key, String(item));
        }
      } else url.searchParams.set(key, String(raw));
    }
    const idempotent = ['GET', 'HEAD', 'OPTIONS'].includes(upperMethod);
    // A 429 is refused before processing, so every method may wait and retry it;
    // network errors and 5xx are retried only for idempotent methods.
    const maxRetries = options.retries ?? 3;
    let refreshed = false;
    for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
      const token = await this.authenticate();
      let response;
      try {
        response = await this.fetch(url, {
          method: upperMethod,
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: options.accept || 'application/json',
            ...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }),
          },
          body: options.body === undefined ? undefined : JSON.stringify(options.body),
          signal: AbortSignal.timeout(this.timeoutMs),
        });
      } catch (error) {
        if (idempotent && attempt < maxRetries) {
          await this.sleep(Math.min(1000 * (2 ** attempt), 5000));
          continue;
        }
        throw new ApiError(`${upperMethod} ${apiPath} failed before receiving a response.`, {
          details: sanitizedText(error?.name || 'NetworkError', this.secrets),
        });
      }
      // Raw SIP messages and setup packages are written to local files
      // verbatim; the JSON path would truncate long strings and redact by key.
      const body = options.raw && response.ok ? await response.text() : await responseBody(response, this.secrets);
      if (response.ok) {
        return {
          status: response.status,
          body,
          contextId: response.headers.get('inin-correlation-id') || response.headers.get('x-correlation-id'),
        };
      }
      if (response.status === 401 && !refreshed) {
        refreshed = true;
        this.accessToken = null;
        this.expiresAt = 0;
        await this.authenticate(true);
        attempt -= 1;
        continue;
      }
      if (response.status === 429 && attempt < maxRetries) {
        const retryAfter = Number(response.headers.get('retry-after'));
        await this.sleep(Number.isFinite(retryAfter) ? retryAfter * 1000 : Math.min(1000 * (2 ** attempt), 5000));
        continue;
      }
      if (idempotent && response.status >= 500 && attempt < maxRetries) {
        await this.sleep(Math.min(1000 * (2 ** attempt), 5000));
        continue;
      }
      throw errorFromResponse(response, body, `${upperMethod} ${apiPath}`, this.secrets);
    }
    throw new ApiError(`${upperMethod} ${apiPath} exhausted retries.`);
  }

  /**
   * Classify a signed transfer URL. Only the region's own Genesys hosts and
   * Amazon S3 are reachable; the bearer token is only ever attached for the
   * region's api/apps host. Errors name the host, never the URL.
   */
  transferTarget(rawUrl) {
    let url;
    try {
      url = new URL(String(rawUrl));
    } catch {
      throw new ApiError('Transfer URL is not a valid absolute URL.');
    }
    if (url.protocol !== 'https:') throw new ApiError('Transfer URL must use HTTPS.');
    if (url.username || url.password) throw new ApiError('Transfer URL must not carry user info.');
    const host = url.hostname.toLowerCase();
    const regionHost = String(this.region.host || new URL(this.region.apiBase).hostname.replace(/^api\./, '')).toLowerCase();
    if (host === `api.${regionHost}` || host === `apps.${regionHost}`) return { url, kind: 'genesys', host };
    // Signed links also come from other region hosts (api-downloads., fileupload.);
    // they carry their own signature and never get the token.
    if (host.endsWith(`.${regionHost}`) && /^[a-z0-9-]+$/.test(host.slice(0, -regionHost.length - 1))) return { url, kind: 'regional', host };
    if (host === 'amazonaws.com' || host.endsWith('.amazonaws.com')) return { url, kind: 'storage', host };
    throw new ApiError(`Refusing to transfer to host ${host}: only the region's own Genesys hosts and Amazon S3 are allowed.`);
  }

  /**
   * Move a file to or from a signed URL. The URL is registered as a secret
   * before anything can fail, and the response is returned as a Buffer.
   */
  async transfer(method, rawUrl, options = {}) {
    const upperMethod = method.toUpperCase();
    if (!['GET', 'PUT', 'POST'].includes(upperMethod)) throw new Error(`Unsupported transfer method: ${upperMethod}`);
    this.addSecret(String(rawUrl));
    let target = this.transferTarget(rawUrl);
    const headers = {};
    for (const [name, value] of Object.entries(options.headers || {})) {
      if (!HEADER_NAME.test(name) || FORBIDDEN_TRANSFER_HEADERS.has(name.toLowerCase())) {
        throw new ApiError(`Refusing transfer header ${HEADER_NAME.test(name) ? name : '<invalid>'}.`);
      }
      const text = String(value);
      if (/[\r\n]/.test(text)) throw new ApiError(`Transfer header ${name} contains a line break.`);
      // Signed-upload headers can carry session tokens; short values are
      // content types and encryption modes, and scrubbing those would mangle output.
      if (text.length >= 20) this.addSecret(text);
      headers[name] = text;
    }
    const maxBytes = options.maxBytes || MAX_TRANSFER_BYTES;
    const attempts = upperMethod === 'GET' ? 3 : 1;
    for (let redirects = 0; redirects <= MAX_REDIRECTS; redirects += 1) {
      let response;
      for (let attempt = 0; attempt < attempts; attempt += 1) {
        const requestHeaders = { ...headers };
        if (target.kind === 'genesys' && options.auth) requestHeaders.Authorization = `Bearer ${await this.authenticate()}`;
        try {
          response = await this.fetch(target.url, {
            method: upperMethod,
            headers: requestHeaders,
            body: options.body,
            redirect: 'manual',
            signal: AbortSignal.timeout(options.timeoutMs || 120000),
          });
        } catch (error) {
          if (attempt + 1 < attempts) {
            await this.sleep(Math.min(1000 * (2 ** attempt), 5000));
            continue;
          }
          throw new ApiError(`${upperMethod} transfer to ${target.host} failed before receiving a response.`, {
            details: sanitizedText(error?.name || 'NetworkError', this.secrets),
          });
        }
        if (response.status >= 500 && attempt + 1 < attempts) {
          await this.sleep(Math.min(1000 * (2 ** attempt), 5000));
          continue;
        }
        break;
      }
      if ([301, 302, 303, 307, 308].includes(response.status)) {
        const location = response.headers.get('location');
        if (!location) throw new ApiError(`Transfer redirect from ${target.host} had no location.`, { status: response.status });
        const next = new URL(location, target.url).toString();
        this.addSecret(next);
        target = this.transferTarget(next);
        continue;
      }
      const declared = Number(response.headers.get('content-length'));
      if (Number.isFinite(declared) && declared > maxBytes) {
        throw new ApiError(`Transfer from ${target.host} exceeds ${maxBytes} bytes.`, { status: response.status });
      }
      const buffer = Buffer.from(await response.arrayBuffer());
      if (buffer.length > maxBytes) throw new ApiError(`Transfer from ${target.host} exceeds ${maxBytes} bytes.`, { status: response.status });
      if (!response.ok) {
        throw new ApiError(`${upperMethod} transfer to ${target.host} failed with HTTP ${response.status}.`, {
          status: response.status,
          details: sanitizedText(buffer.toString('utf8', 0, Math.min(buffer.length, 600)), this.secrets),
        });
      }
      return {
        status: response.status,
        buffer,
        contentType: response.headers.get('content-type') || null,
        host: target.host,
      };
    }
    throw new ApiError('Transfer followed too many redirects.');
  }
}

module.exports = {
  ApiError,
  GenesysClient,
  MAX_TRANSFER_BYTES,
  isSecretKey,
  sanitizedText,
  sanitizedValue,
};
