'use strict';

const { RestClient } = require('./rest-client');
const { SafeError, scrubText } = require('./scrub');

const DEFAULT_OPENAI_BASE_URL = 'https://api.openai.com';
const DEFAULT_FIXTURE_MODEL = 'gpt-realtime-2.1-mini';
const DEFAULT_AUDIO_REST_MODEL = 'gpt-audio-1.5';
// Built-in Realtime/Live voices (verified 2026-12-01). Flagship voices: marin, cedar.
// Custom voices are referenced as { id: "voice_..." }.
const OPENAI_REALTIME_VOICES = Object.freeze(['marin', 'cedar', 'alloy', 'ash', 'ballad', 'coral', 'echo', 'sage', 'shimmer', 'verse']);
const CUSTOM_VOICE_ID_PATTERN = /^voice_[A-Za-z0-9_-]+$/;
// Testing harness: a recording not ready yet may answer 400 (vendor/voice-uat/README.md, edit 7).
const RETRYABLE_CONTENT_STATUSES = new Set([202, 400, 404, 409, 429, 500, 502, 503, 504]);

class OpenAiApiError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = 'OpenAiApiError';
    this.status = details.status ?? 0;
    this.code = details.code ?? null;
  }
}

function defaultSocketFactory(url, headers) {
  if (typeof WebSocket !== 'function') throw new SafeError('Node.js 22 or later (built-in WebSocket) is required.', 'NODE_VERSION');
  return new WebSocket(url, { headers });
}

function normalizeRealtimeVoice(voice) {
  if (voice && typeof voice === 'object' && typeof voice.id === 'string' && voice.id.trim()) {
    return { id: voice.id.trim() };
  }
  const text = String(voice || 'marin').trim();
  if (CUSTOM_VOICE_ID_PATTERN.test(text)) return { id: text };
  return text.toLowerCase() || 'marin';
}

function normalizeRealtimeUsage(usage) {
  if (!usage || typeof usage !== 'object') return null;
  const details = usage.input_token_details || {};
  const cached = details.cached_tokens_details || {};
  const output = usage.output_token_details || {};
  const facts = {
    input_tokens: usage.input_tokens,
    output_tokens: usage.output_tokens,
    input_audio_tokens: details.audio_tokens,
    input_text_tokens: details.text_tokens,
    cached_audio_tokens: cached.audio_tokens,
    cached_text_tokens: cached.text_tokens,
    output_text_tokens: output.text_tokens,
    output_audio_tokens: output.audio_tokens,
  };
  return Object.fromEntries(
    Object.entries(facts)
      .filter(([, value]) => Number.isFinite(Number(value)) && Number(value) > 0)
      .map(([key, value]) => [key, Number(value)]),
  );
}

function normalizeChatCompletionUsage(usage) {
  if (!usage || typeof usage !== 'object') return null;
  const promptDetails = usage.prompt_tokens_details || {};
  const completionDetails = usage.completion_tokens_details || {};
  const inputAudio = Number(promptDetails.audio_tokens) || 0;
  const inputTokens = Number(usage.prompt_tokens) || 0;
  const inputText = Number.isFinite(Number(promptDetails.text_tokens))
    ? Number(promptDetails.text_tokens)
    : Math.max(0, inputTokens - inputAudio);
  const outputAudio = Number(completionDetails.audio_tokens) || 0;
  const outputTokens = Number(usage.completion_tokens) || 0;
  const outputText = Number.isFinite(Number(completionDetails.text_tokens))
    ? Number(completionDetails.text_tokens)
    : Math.max(0, outputTokens - outputAudio);
  const facts = {
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    input_audio_tokens: inputAudio,
    input_text_tokens: inputText,
    cached_text_tokens: Number(promptDetails.cached_tokens) || 0,
    output_audio_tokens: outputAudio,
    output_text_tokens: outputText,
  };
  return Object.fromEntries(
    Object.entries(facts)
      .filter(([, value]) => Number.isFinite(value) && value > 0),
  );
}

function toChatCompletionTool(tool) {
  if (!tool || typeof tool !== 'object') return tool;
  if (tool.type === 'function' && tool.function && typeof tool.function === 'object') return tool;
  return {
    type: 'function',
    function: {
      name: tool.name,
      ...(tool.description ? { description: tool.description } : {}),
      ...(tool.parameters ? { parameters: tool.parameters } : {}),
    },
  };
}

function toChatCompletionToolChoice(toolChoice) {
  if (!toolChoice || typeof toolChoice === 'string') return toolChoice;
  if (toolChoice.type === 'function' && toolChoice.function?.name) return toolChoice;
  if (toolChoice.type === 'function' && toolChoice.name) {
    return { type: 'function', function: { name: toolChoice.name } };
  }
  return toolChoice;
}

/**
 * OpenAI Voice UAT client:
 * - GPT-Live dial-in SIP sessions (create, hangup, stereo content download)
 * - Realtime WS single-turn barge-in fixture synthesis (24 kHz PCM16LE via gpt-realtime-2.1-mini)
 * - Chat Completions audio input REST fallback (gpt-audio-1.5)
 */
class OpenAiClient extends RestClient {
  constructor({ apiKey, baseUrl = DEFAULT_OPENAI_BASE_URL, fetchImpl = globalThis.fetch, timeoutMs = 30000, sleep, createSocket = defaultSocketFactory } = {}) {
    super({ apiKey, baseUrl, fetchImpl, timeoutMs, sleep, ErrorClass: OpenAiApiError, vendorLabel: 'OpenAI', credentialHint: 'load it from openai-realtime.json' });
    this.createSocket = createSocket;
  }

  /** Realtime WebSocket base for this API host (EU data residency projects use eu.api.openai.com). */
  realtimeBase() {
    const url = new URL(this.baseUrl);
    return `wss://${url.host}/v1/realtime`;
  }

  /** Live sideband base for this API host: <base>/{session_id}/attach. */
  liveBase() {
    const url = new URL(this.baseUrl);
    return `wss://${url.host}/v1/live/sessions`;
  }

  async listModels() {
    const { body, headers } = await this.request('GET', '/v1/models');
    const reported = String(headers?.get?.('openai-project') || '').trim();
    this.reportedProjectId = /^proj_[A-Za-z0-9]{8,64}$/.test(reported) ? reported : null;
    return (Array.isArray(body?.data) ? body.data : []).map((model) => model.id).filter(Boolean);
  }

  /**
   * Starts a GPT-Live session that dials out over SIP (dial-in mode). Never retried: every accepted
   * request places a call. The response arrives before the callee answers.
   */
  async createLiveSession(body) {
    const { body: created } = await this.request('POST', '/v1/live/sessions', { body, retries: 0 });
    return { id: created?.session?.id || created?.id || null };
  }

  async hangupLiveSession(sessionId) {
    await this.request('POST', `/v1/live/sessions/${encodeURIComponent(sessionId)}/hangup`, { retries: 1 });
    return true;
  }

  /**
   * Downloads the stored dual-channel (L/R stereo) WAV recording of a finished GPT-Live session
   * (requires store: true on session creation). Returns a binary Buffer.
   */
  async downloadLiveSessionContent(sessionId, { retries = 7, retryDelayMs = 1500 } = {}) {  // edit 7: about 42 s
    if (!sessionId) throw new OpenAiApiError('sessionId is required to download live session content.', { status: 400, code: 'invalid_session_id' });
    const apiPath = `/v1/live/sessions/${encodeURIComponent(sessionId)}/content`;
    const url = new URL(apiPath, `${this.baseUrl}/`);
    for (let attempt = 0; attempt <= retries; attempt += 1) {
      let response;
      try {
        response = await this.fetch(url, {
          method: 'GET',
          headers: {
            Authorization: `Bearer ${this.apiKey}`,
            Accept: 'audio/wav, application/octet-stream, */*',
          },
          signal: AbortSignal.timeout(Math.max(this.timeoutMs, 60000)),
        });
      } catch (error) {
        if (attempt < retries) {
          await this.sleep(retryDelayMs * (attempt + 1));
          continue;
        }
        throw new OpenAiApiError(`GET ${apiPath} failed before a response arrived (${error?.name || 'NetworkError'}).`);
      }
      const data = Buffer.from(await response.arrayBuffer());
      if (response.ok && response.status !== 202 && data.length > 0) return data;
      let code = null;
      let summary = '';
      try {
        const parsed = JSON.parse(data.toString('utf8'));
        code = parsed?.error?.code || parsed?.error?.type || null;
        summary = scrubText(String(parsed?.error?.message || '')).slice(0, 200);
      } catch {
        code = null;
      }
      if (RETRYABLE_CONTENT_STATUSES.has(response.status) && attempt < retries) {
        const retryAfter = Number(response.headers?.get?.('retry-after'));
        await this.sleep(Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter * 1000 : retryDelayMs * (attempt + 1));
        continue;
      }
      throw new OpenAiApiError(`GET ${apiPath} returned HTTP ${response.status}${summary ? `: ${summary}` : ''}`, { status: response.status, code });
    }
    throw new OpenAiApiError(`GET ${apiPath} exhausted retries.`);
  }

  /**
   * Generates raw mono PCM16LE 24 kHz fixture audio via single-turn Realtime WebSocket
   * (gpt-realtime-2.1-mini by default). Honors both built-in voice names and custom { id: "voice_..." }
   * voice objects, plus rich persona delivery instructions so barge-in clips match the live caller.
   * Returns a Buffer (with non-enumerable .usage and .model metadata attached).
   */
  synthesizeFixturePcm24({ text, voice = 'marin', instructions, model = DEFAULT_FIXTURE_MODEL, createSocket = this.createSocket, timeoutMs = 45000 } = {}) {
    const line = String(text || '').trim();
    if (!line) return Promise.reject(new OpenAiApiError('synthesizeFixturePcm24 requires non-empty text.', { status: 400, code: 'empty_text' }));
    const resolvedVoice = normalizeRealtimeVoice(voice);
    const systemInstructions = [
      'You are recording a single short spoken line for a real phone caller interrupting an automated agent.',
      'Speak ONLY the exact text provided by the user, verbatim, with zero preamble, commentary, or extra words.',
      'Match the requested persona emotion, speaking rate, locale/accent, and natural phone delivery.',
      instructions ? String(instructions).trim() : '',
    ].filter(Boolean).join('\n');

    return new Promise((resolve, reject) => {
      const chunks = [];
      let usage = null;
      let settled = false;
      let socket;
      const done = (error, result) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try {
          socket?.close();
        } catch {
          // ignore close errors
        }
        if (error) reject(error);
        else resolve(result);
      };
      const timer = setTimeout(() => {
        done(new OpenAiApiError(`Fixture synthesis timed out after ${timeoutMs} ms on ${model}.`, { status: 504, code: 'fixture_timeout' }));
      }, timeoutMs);

      try {
        socket = createSocket(`${this.realtimeBase()}?model=${encodeURIComponent(model)}`, { Authorization: `Bearer ${this.apiKey}` });
      } catch (error) {
        done(new OpenAiApiError(`Fixture synthesis socket failed (${error?.name || 'Error'}).`, { code: error?.code || 'socket_error' }));
        return;
      }

      const send = (payload) => socket.send(JSON.stringify(payload));
      socket.addEventListener('open', () => {
        try {
          send({
            type: 'session.update',
            session: {
              type: 'realtime',
              instructions: systemInstructions,
              output_modalities: ['audio'],
              audio: {
                input: { turn_detection: null },
                output: {
                  format: { type: 'audio/pcm', rate: 24000 },
                  voice: resolvedVoice,
                },
              },
            },
          });
          send({
            type: 'conversation.item.create',
            item: {
              type: 'message',
              role: 'user',
              content: [{ type: 'input_text', text: line }],
            },
          });
          send({
            type: 'response.create',
            response: { output_modalities: ['audio'] },
          });
        } catch (error) {
          done(new OpenAiApiError(`Fixture synthesis send failed (${error?.name || 'Error'}).`, { code: 'socket_send_error' }));
        }
      });

      socket.addEventListener('message', (message) => {
        let event;
        try {
          event = JSON.parse(String(message?.data ?? ''));
        } catch {
          return;
        }
        if ((event.type === 'response.output_audio.delta' || event.type === 'response.audio.delta') && typeof event.delta === 'string') {
          chunks.push(Buffer.from(event.delta, 'base64'));
        } else if (event.type === 'response.done') {
          usage = normalizeRealtimeUsage(event.response?.usage);
          const status = event.response?.status;
          if (status === 'failed') {
            const errInfo = event.response?.status_details?.error || {};
            done(new OpenAiApiError(
              `Fixture synthesis failed on ${model}: ${scrubText(String(errInfo.message || errInfo.code || 'response_failed')).slice(0, 200)}`,
              { status: 500, code: errInfo.code || errInfo.type || 'response_failed' },
            ));
            return;
          }
          const raw = Buffer.concat(chunks);
          const pcm = raw.length % 2 ? raw.subarray(0, raw.length - 1) : raw;
          if (!pcm.length) {
            done(new OpenAiApiError(`Fixture synthesis returned empty audio on ${model}.`, { status: 502, code: 'empty_audio' }));
            return;
          }
          Object.defineProperties(pcm, {
            usage: { value: usage, enumerable: false },
            model: { value: model, enumerable: false },
          });
          done(null, pcm);
        } else if (event.type === 'error') {
          const code = event.error?.code || event.error?.type || 'realtime_error';
          const msg = scrubText(String(event.error?.message || code)).slice(0, 200);
          done(new OpenAiApiError(`Fixture synthesis error on ${model}: ${msg}`, { status: Number(event.error?.status) || 400, code }));
        }
      });

      socket.addEventListener('error', () => {
        done(new OpenAiApiError(`Fixture synthesis WebSocket error on ${model}.`, { status: 0, code: 'socket_error' }));
      });

      socket.addEventListener('close', () => {
        if (!settled) {
          done(new OpenAiApiError(`Fixture synthesis WebSocket closed before audio finished on ${model}.`, { status: 0, code: 'socket_closed' }));
        }
      });
    });
  }

  /** Backward-compatible alias delegating to synthesizeFixturePcm24 (Realtime WS, no deprecated TTS). */
  synthesizeSpeech(options = {}) {
    const model = options.model && !/tts/i.test(String(options.model)) ? options.model : DEFAULT_FIXTURE_MODEL;
    return this.synthesizeFixturePcm24({ ...options, model });
  }

  /**
   * Optional Arch D3 REST post-call audio judge via POST /v1/chat/completions with input_audio.
   * Does not auto-retry (callers apply a bounded 1-retry guard on transient 5xx/network only).
   */
  async createAudioChatCompletion({
    model = DEFAULT_AUDIO_REST_MODEL,
    audioBase64,
    audioFormat = 'wav',
    systemPrompt = null,
    userPrompt = null,
    tools = null,
    toolChoice = null,
    maxCompletionTokens = null,
  } = {}) {
    if (!audioBase64 || typeof audioBase64 !== 'string') {
      throw new OpenAiApiError('createAudioChatCompletion requires base64 audioBase64.', { status: 400, code: 'invalid_audio' });
    }
    const messages = [];
    if (systemPrompt) messages.push({ role: 'system', content: String(systemPrompt) });
    const userContent = [];
    if (userPrompt) userContent.push({ type: 'text', text: String(userPrompt) });
    userContent.push({
      type: 'input_audio',
      input_audio: {
        data: audioBase64,
        format: String(audioFormat || 'wav').toLowerCase(),
      },
    });
    messages.push({ role: 'user', content: userContent });

    const body = {
      model,
      modalities: ['text'],
      messages,
      ...(Array.isArray(tools) && tools.length ? { tools: tools.map(toChatCompletionTool) } : {}),
      ...(toolChoice ? { tool_choice: toChatCompletionToolChoice(toolChoice) } : {}),
      ...(Number.isFinite(Number(maxCompletionTokens)) && Number(maxCompletionTokens) > 0 ? { max_completion_tokens: Math.round(Number(maxCompletionTokens)) } : {}),
    };

    const { body: responseBody } = await this.request('POST', '/v1/chat/completions', { body, retries: 0 });
    const choice = Array.isArray(responseBody?.choices) ? responseBody.choices[0] : null;
    const message = choice?.message || null;
    const toolCall = Array.isArray(message?.tool_calls) && message.tool_calls.length ? message.tool_calls[0] : null;
    return {
      id: responseBody?.id || null,
      model: responseBody?.model || model,
      message,
      toolCall,
      usage: normalizeChatCompletionUsage(responseBody?.usage),
      raw: responseBody,
    };
  }

  async listVoices() {
    return openAiVoiceList();
  }
}

function openAiVoiceList() {
  return OPENAI_REALTIME_VOICES.map((name) => ({
    voiceId: name,
    name,
    language: 'multilingual',
    custom: false,
    recommended: name === 'marin' || name === 'cedar',
    tier: name === 'marin' || name === 'cedar' ? 'flagship' : 'standard',
  }));
}

module.exports = {
  DEFAULT_AUDIO_REST_MODEL,
  DEFAULT_FIXTURE_MODEL,
  DEFAULT_OPENAI_BASE_URL,
  OPENAI_REALTIME_VOICES,
  OpenAiApiError,
  OpenAiClient,
  normalizeChatCompletionUsage,
  normalizeRealtimeUsage,
  normalizeRealtimeVoice,
  openAiVoiceList,
};
