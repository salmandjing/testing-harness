'use strict';

const { DEFAULT_METRIC_LIMITS } = require('./policy');

function resolveOutboundGreeting(config = {}) {
  const genesys = config.genesys || {};
  const greeting = genesys.outbound_greeting || genesys.production_greeting || genesys.greeting;
  if (!greeting || typeof greeting !== 'string') return null;
  const trimmed = greeting.trim();
  return trimmed.length ? trimmed : null;
}

function estimateFlowGreetingLimitMs(greeting) {
  const words = String(greeting).trim().split(/\s+/).filter(Boolean).length;
  return Math.min(15000, Math.max(6500, 800 + words * 200));
}

function explicitFirstSpeechLimit(suite = {}, uat = {}) {
  if (uat?.metric_limits && uat.metric_limits.time_to_first_agent_speech_ms !== undefined) {
    return uat.metric_limits.time_to_first_agent_speech_ms;
  }
  if (suite?.metric_limits && suite.metric_limits.time_to_first_agent_speech_ms !== undefined) {
    return suite.metric_limits.time_to_first_agent_speech_ms;
  }
  return undefined;
}

function applyFlowGreetingMetricLimits(config, suite, uat, metricLimits) {
  const greeting = resolveOutboundGreeting(config);
  const explicit = explicitFirstSpeechLimit(suite, uat);
  const context = {};
  if (greeting) context.time_to_first_agent_speech_ms = { includes_flow_greeting: true, greeting_words: String(greeting).trim().split(/\s+/).filter(Boolean).length };
  if (greeting && explicit === undefined) {
    const derived = estimateFlowGreetingLimitMs(greeting);
    metricLimits.time_to_first_agent_speech_ms = derived;
    context.time_to_first_agent_speech_ms = {
      ...context.time_to_first_agent_speech_ms,
      derived_limit: true,
      default_without_greeting: DEFAULT_METRIC_LIMITS.time_to_first_agent_speech_ms,
    };
  } else if (explicit !== undefined) {
    context.time_to_first_agent_speech_ms = {
      ...context.time_to_first_agent_speech_ms,
      suite_override: true,
    };
  }
  return context;
}

module.exports = {
  applyFlowGreetingMetricLimits,
  estimateFlowGreetingLimitMs,
  explicitFirstSpeechLimit,
  resolveOutboundGreeting,
};