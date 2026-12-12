'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { SafeError } = require('./scrub');
const { loadConfig, readJsonIfExists } = require('./suite');

const TEMPLATE_DIR = path.resolve(__dirname, '..', '..', 'templates');

function yamlEscape(value) {
  return String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

function architectString(value) {
  return String(value).replace(/["\r\n]/g, ' ').trim();
}

function renderValues(config) {
  const genesys = config.genesys || {};
  const ava = config.ava || {};
  const avaName = ava.mode === 'direct' ? ava.name : ava.test_copy?.name || ava.name;
  return {
    inboundFlowName: genesys.inbound_flow?.name,
    botFlowName: genesys.bot_flow?.name,
    divisionName: genesys.division?.name,
    divisionId: genesys.division?.id,
    language: genesys.language || 'en-us',
    avaName,
    enableBargeIn: genesys.bot_settings?.enable_barge_in === false ? 'false' : 'true',
    noInputsTimeoutSeconds: Number(genesys.bot_settings?.no_inputs_timeout_seconds || 7),
    evaluationSchemaName: genesys.evaluation_schema?.name || 'Voice UAT Evaluation',
  };
}

const FLOW_VARIABLE = /^Flow\.[A-Za-z_][A-Za-z0-9_]*$/;
const HANDED_OVER = '(IsSet(Flow.bot_exit_reason) AND Flow.bot_exit_reason == "AgentRequestedByUser") OR (IsSet(Flow.ava_exit_reason) AND (Flow.ava_exit_reason == "Escalation" OR Flow.ava_exit_reason == "Guardrails"))';

function flowVariable(name, where) {
  if (!FLOW_VARIABLE.test(String(name))) throw new SafeError(`${where}: ${name} is not a Flow.<name> variable.`, 'CONFIG_INVALID');
  return name;
}

// How the UAT inbound flow calls the bot flow: config.genesys.bot_flow.call mirrors the
// production calling flow (inputs from the suite's fictional lead, outputs, handoff flag).
function botCallBlocks(call, lead, missing) {
  const inputs = Object.entries(call?.inputs || {});
  const outputs = Object.entries(call?.outputs || { 'Flow.ava_exit_reason': 'Flow.ava_exit_reason' });
  const inputLines = inputs.map(([variable, leadKey]) => {
    const value = lead?.[leadKey];
    if (value === undefined || value === null) missing.add(`suite.lead.${leadKey}`);
    return `  ${flowVariable(variable, 'bot_flow.call.inputs')}:\n    lit: "${yamlEscape(architectString(value ?? ''))}"`;
  });
  const outputLines = outputs.map(([output, target]) => `  ${flowVariable(output, 'bot_flow.call.outputs')}:\n    var: ${flowVariable(target, 'bot_flow.call.outputs')}`);
  const handoff = outputs.some(([, target]) => target === 'Flow.handoff');
  return {
    BOT_INPUT_TEXT: call?.input_text === undefined ? 'inputText:\n  noValue: true' : `inputText:\n  exp: "${yamlEscape(JSON.stringify(String(call.input_text)))}"`,
    BOT_INPUTS: inputLines.length ? `inputs:\n${inputLines.join('\n')}` : 'inputs: {}',
    BOT_OUTPUTS: `outputs:\n${outputLines.join('\n')}`,
    HANDOFF_DEFAULT: call?.handoff_default === true ? 'lit: true' : 'noValue: true',
    HANDOFF_CONDITION: `exp: "${yamlEscape(`${HANDED_OVER}${handoff ? ' OR (IsSet(Flow.handoff) AND Flow.handoff)' : ''}`)}"`,
  };
}

// Testing harness: the AVA's start values on the template bot flow (vendor/voice-uat/README.md, edit 6).
function avaInputBlock(inputs) {
  const entries = Object.entries(inputs || {});
  if (!entries.length) return 'inputs: {}';
  const lines = entries.map(([name, held]) => {
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw new SafeError(`bot_flow.ava_inputs: ${name} is not an AVA input name.`, 'CONFIG_INVALID');
    const value = held?.value;
    const bare = typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value));
    return `  ${name}:\n    lit: ${bare ? String(value) : `"${yamlEscape(architectString(value ?? ''))}"`}`;
  });
  return `inputs:\n${lines.join('\n')}`;
}

// Testing harness: the bot flow's re-prompt apologies, in the line's language (README, edit 11).
const APOLOGIES = Object.freeze({
  APOLOGY_NO_MATCH: ['no_match', 'Sorry.'],
  APOLOGY_NO_INPUT: ['no_input', "Sorry, I didn't hear you."],
  APOLOGY_NO_TO_CONFIRMATION: ['no_to_confirmation', 'My mistake.'],
  APOLOGY_CONFIRMATION_NO_MATCH: ['confirmation_no_match', 'Sorry, please say yes or no.'],
  APOLOGY_CONFIRMATION_NO_INPUT: ['confirmation_no_input', "Sorry, I didn't hear you. Please say yes or no."],
});
function apologyBlocks(given) {
  const said = given && typeof given === 'object' ? given : {};
  return Object.fromEntries(Object.entries(APOLOGIES).map(([block, [key, english]]) => {
    const text = typeof said[key] === 'string' && said[key].trim() ? said[key] : english;
    return [block, `exp: "${yamlEscape(`MakeCommunication("${architectString(text)}")`)}"`];
  }));
}

function inboundStartActions(genesys) {
  const actions = [];
  if (genesys.outbound_transcription === true || genesys.inbound_transcription === true) {
    actions.push('- transcription:', '    name: Transcription', '    enableTranscription:', '      lit: true');
  }
  const pause = Math.round(Number(genesys.initial_pause_ms || 0));
  if (pause > 0) {
    actions.push('- playAudio:', '    name: Initial pause', '    audio:', `      exp: AudioPlaybackOptions(ToAudioBlank(${Math.min(pause, 15000)}), false)`);
  }
  const greeting = genesys.inbound_greeting || genesys.outbound_greeting;
  if (greeting) {
    actions.push('- playAudio:', '    name: Production greeting', '    audio:', `      exp: "${yamlEscape(`AudioPlaybackOptions(ToAudioTTS("${architectString(greeting)}"), false)`)}"`);
  }
  return actions.join('\n');
}

function renderBlocks(config, { lead = null, missing = new Set() } = {}) {
  const genesys = config.genesys || {};
  const blocks = { ...botCallBlocks(genesys.bot_flow?.call, lead, missing) };
  blocks.AVA_INPUTS = avaInputBlock(genesys.bot_flow?.ava_inputs);  // edit 6
  Object.assign(blocks, apologyBlocks(genesys.bot_settings?.apologies));  // edit 11
  const start = inboundStartActions(genesys);
  if (start) {
    blocks.OUTBOUND_START_ACTIONS = start;
    blocks.INBOUND_START_ACTIONS = start;
  }
  if (genesys.tts?.engine && genesys.tts?.voice) {
    blocks.TTS_BLOCK = `textToSpeech:\n  "${yamlEscape(genesys.tts.engine)}":\n    voice: "${yamlEscape(genesys.tts.voice)}"`;
  }
  if (genesys.stt?.engine) {
    blocks.STT_BLOCK = `speechToText:\n  engine:\n    name: "${yamlEscape(genesys.stt.engine)}"`;
  }
  if (genesys.greeting) {
    blocks.GREETING_ACTIONS = `- communicate:\n    name: Greeting\n    communication:\n      exp: "${yamlEscape(`MakeCommunication("${architectString(genesys.greeting)}")`)}"`;
  }
  blocks.ESCALATION_ACTIONS = genesys.queue?.name
    ? [
      '- transferToAcd:',
      '    name: Transfer to the escalation queue',
      '    targetQueue:',
      '      lit:',
      `        name: "${yamlEscape(genesys.queue.name)}"`,
      '    preTransferAudio:',
      '      tts: Escalation reached. End of test.',
      '    failureTransferAudio:',
      '      tts: Escalation reached but the transfer failed.',
      '    priority:',
      '      lit: 0',
      '    preferredAgents:',
      '      noValue: true',
      '    languageSkill:',
      '      noValue: true',
      '    failureOutputs:',
      '      errorType:',
      '        noValue: true',
      '      errorMessage:',
      '        noValue: true',
    ].join('\n')
    : ['- playAudio:', '    name: Escalation reached', '    audio:', '      tts: Escalation reached.'].join('\n');
  return blocks;
}

function renderJsonTemplate(templateName, values, missing) {
  const template = JSON.parse(fs.readFileSync(path.join(TEMPLATE_DIR, 'genesys', templateName), 'utf8'));
  const walk = (node) => {
    if (typeof node === 'string') {
      const whole = node.match(/^\{\{(\w+)\}\}$/);
      if (whole) {
        const value = values[whole[1]];
        if (value === undefined || value === null || value === '') {
          missing.add(whole[1]);
          return node;
        }
        return value;
      }
      return node.replace(/\{\{(\w+)\}\}/g, (match, key) => {
        const value = values[key];
        if (value === undefined || value === null || value === '') {
          missing.add(key);
          return match;
        }
        return String(value);
      });
    }
    if (Array.isArray(node)) return node.map(walk);
    if (node && typeof node === 'object') return Object.fromEntries(Object.entries(node).map(([key, child]) => [key, walk(child)]));
    return node;
  };
  return walk(template);
}

function renderYamlTemplate(templateName, values, blocks, missing) {
  let text = fs.readFileSync(path.join(TEMPLATE_DIR, 'flows', templateName), 'utf8');
  text = text.replace(/^([ \t]*)\{\{([A-Z_]+)\}\}[ \t]*\r?\n/gm, (match, indent, key) => {
    const block = blocks[key];
    if (!block) return '';
    return `${block.split('\n').map((line) => (line ? `${indent}${line}` : line)).join('\n')}\n`;
  });
  text = text.replace(/"\{\{(\w+)\}\}"/g, (match, key) => {
    const value = values[key];
    if (value === undefined || value === null || value === '') {
      missing.add(key);
      return match;
    }
    return `"${yamlEscape(value)}"`;
  });
  text = text.replace(/\{\{(\w+)\}\}/g, (match, key) => {
    const value = values[key];
    if (value === undefined || value === null || value === '') {
      missing.add(key);
      return match;
    }
    return String(value);
  });
  return text;
}

const TARGETS = Object.freeze({
  'bot-flow': { file: 'uat-bot.yaml', kind: 'yaml', template: 'uat-bot.yaml' },
  'inbound-flow': { file: 'uat-inbound.yaml', kind: 'yaml', template: 'uat-inbound.yaml' },
  'evaluation-schema': { file: 'evaluation-schema.json', kind: 'json', template: 'evaluation-schema.json' },
});

function renderGenesysAssets(voiceDir, what = 'all') {
  const config = loadConfig(voiceDir);
  const values = renderValues(config);
  const suite = readJsonIfExists(path.join(voiceDir, 'suite.json'));
  const leadMissing = new Set();
  const blocks = renderBlocks(config, { lead: suite?.lead || null, missing: leadMissing });
  const names = what === 'all' ? Object.keys(TARGETS) : String(what).split(',').map((item) => item.trim()).filter(Boolean);
  const outDir = path.join(voiceDir, 'genesys');
  fs.mkdirSync(outDir, { recursive: true });
  const results = [];
  for (const name of names) {
    const target = TARGETS[name];
    if (!target) throw new SafeError(`Unknown render target ${name}. Use ${Object.keys(TARGETS).join(', ')} or all.`, 'ARG_INVALID');
    if (name === 'bot-flow' && config.genesys?.bot_flow?.source === 'clone') {
      results.push({ target: name, file: path.join(outDir, target.file), ready: true, skipped: true, missing: [], note: 'config.genesys.bot_flow.source is clone: the cloned production bot flow is kept, not overwritten.' });
      continue;
    }
    const mode = config.genesys?.evaluation_store?.mode || 'api';
    if (name === 'evaluation-schema' && mode === 'off') {
      results.push({ target: name, file: path.join(outDir, target.file), ready: true, skipped: true, missing: [], note: 'config.genesys.evaluation_store.mode is off: not needed.' });
      continue;
    }
    const missing = new Set(name === 'inbound-flow' ? leadMissing : []);
    const content = target.kind === 'json'
      ? `${JSON.stringify(renderJsonTemplate(target.template, values, missing), null, 2)}\n`
      : renderYamlTemplate(target.template, values, blocks, missing);
    fs.writeFileSync(path.join(outDir, target.file), content, 'utf8');
    results.push({ target: name, file: path.join(outDir, target.file), ready: missing.size === 0, missing: [...missing] });
  }
  const warnings = [];
  if (!blocks.TTS_BLOCK) warnings.push('config.genesys.tts is empty: the inbound UAT flow will use the platform default voice, not the production voice. Copy engine and voice from the production inbound flow.');
  if (!config.genesys?.queue?.name) warnings.push('No escalation queue chosen: escalations will be announced ("Escalation reached") instead of transferred.');
  if (names.includes('inbound-flow') && !config.genesys?.inbound_flow?.name) warnings.push('Set config.genesys.inbound_flow.name (for example "Voice UAT - <AVA name> Inbound (dial-in)") before rendering the inbound flow.');
  return { results, warnings };
}

module.exports = { TARGETS, renderGenesysAssets, renderValues };
