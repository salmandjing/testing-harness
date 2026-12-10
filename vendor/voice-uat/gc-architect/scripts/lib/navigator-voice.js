'use strict';

// A script for test calls to a Navigator voice bot flow. Text sessions
// (navigator-eval) cannot exercise speech recognition, barge-in, timing,
// transfers or screen pops, so these are checked on real calls: what to
// prepare, the calls to make (one per route plus disambiguation, silence,
// re-entry, failed transfer and each language), and what to read afterwards.

const { classifierCategories } = require('./archy');
const { walkAskForIntent } = require('./navigator');

const isMapping = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const cell = (value) => String(value ?? '').replace(/\|/g, '\\|').replace(/\r?\n/g, ' ');
const actionKey = (item) => (isMapping(item) ? Object.keys(item)[0] : null);
const REF_ID = /task\[([^\]]+)\]$/;

function spokenText(binding) {
  const expression = isMapping(binding) && typeof binding.exp === 'string' ? binding.exp : '';
  const match = /^MakeCommunication\("([^"]*)"\)$/.exec(expression.trim());
  return match ? match[1] : null;
}

// Only entries of an actions list are actions; settingsActionDefaults has keys named like actions.
function forEachAction(value, visit, inActions = false) {
  if (Array.isArray(value)) {
    for (const item of value) {
      const key = actionKey(item);
      if (inActions && key && isMapping(item[key])) visit(key, item[key]);
      forEachAction(item, visit);
    }
    return;
  }
  if (!isMapping(value)) return;
  for (const [key, child] of Object.entries(value)) forEachAction(child, visit, key === 'actions');
}

function tasksById(flow) {
  const tasks = new Map();
  for (const item of Array.isArray(flow.tasks) ? flow.tasks : []) {
    if (isMapping(item?.task) && typeof item.task.refId === 'string') tasks.set(item.task.refId, item.task);
  }
  return tasks;
}

function transferQueue(actions) {
  let queue = null;
  forEachAction(actions, (key, body) => {
    if (queue || key !== 'transferToAcd') return;
    const target = body.targetQueue;
    queue = isMapping(target?.lit) && typeof target.lit.name === 'string' ? target.lit.name : (typeof target?.exp === 'string' ? `(expression) ${target.exp}` : '(unnamed queue)');
  }, true);
  return queue;
}

/** What an Agentic Ask for Intent branch does, in words. */
function describeBranch(branch, tasks) {
  if (!isMapping(branch) || branch.none === true) return { kind: 'continue', text: 'carries on after the classification (no action of its own)' };
  const actions = Array.isArray(branch.actions) ? branch.actions : [];
  for (const action of actions) {
    const key = actionKey(action);
    const body = isMapping(action) ? action[key] : null;
    if (key === 'callAgenticVirtualAgent' && isMapping(body?.agenticVirtualAgent)) {
      const agent = Object.keys(body.agenticVirtualAgent)[0];
      return { kind: 'ava', target: agent, text: `the agentic virtual agent "${agent}" takes over` };
    }
    if (key === 'updateData') {
      const statement = (Array.isArray(body?.statements) ? body.statements : []).find((item) => item?.string?.variable === 'Flow.NavigatorRoute');
      if (statement) return { kind: 'exit', target: statement.string.value?.lit ?? null, text: `the bot flow exits with Flow.NavigatorRoute = "${statement.string.value?.lit ?? '?'}" and the calling flow acts on it` };
    }
    if (key === 'jumpToTask' || key === 'callTask') {
      const refId = REF_ID.exec(String(body?.targetTaskRef || ''))?.[1];
      const task = refId ? tasks.get(refId) : null;
      const queue = task ? transferQueue(task.actions) : null;
      if (queue) return { kind: 'queue', target: queue, text: `the caller hears the transfer message and goes to queue "${queue}"` };
      return { kind: 'task', target: task?.name || refId || null, text: `the flow runs task "${task?.name || refId || '?'}"` };
    }
    if (key === 'transferToAcd') {
      const queue = transferQueue([action]);
      return { kind: 'queue', target: queue, text: `the caller goes to queue "${queue}"` };
    }
    if (key === 'exitBotFlow') return { kind: 'exit', target: null, text: 'the bot flow exits to the calling flow' };
    if (key === 'disconnect') return { kind: 'disconnect', target: null, text: 'the call is disconnected' };
  }
  return { kind: 'other', target: null, text: `the flow runs ${actions.map(actionKey).filter(Boolean).join(', ') || 'nothing'}` };
}

function firstSay(testSet, category, intent) {
  const same = (left, right) => String(left ?? '').trim().toLowerCase() === String(right ?? '').trim().toLowerCase();
  const match = (Array.isArray(testSet?.cases) ? testSet.cases : []).find((item) => same(item?.expect?.intent, intent)
    && (item.expect.category === undefined || same(item.expect.category, category)) && typeof item.say?.[0] === 'string' && !/<[^>]+>/.test(item.say[0]));
  return match ? match.say[0] : null;
}

/** The test-call script for a Navigator bot flow document. */
function voiceChecklist(doc, { source = null, testSet = null, date = new Date().toISOString().slice(0, 10) } = {}) {
  const rootKey = Object.keys(doc || {})[0];
  const flow = isMapping(doc?.[rootKey]) ? doc[rootKey] : {};
  const tasks = tasksById(flow);
  const routes = [];
  walkAskForIntent(flow, (action) => {
    const outputs = isMapping(action.outputs) ? action.outputs : {};
    for (const [category, branches] of Object.entries(outputs)) {
      if (['failure', 'timeout', 'maxNoInputs', 'maxNoMatches'].includes(category) || !isMapping(branches)) continue;
      for (const [intent, branch] of Object.entries(branches)) routes.push({ category, intent, ...describeBranch(branch, tasks) });
    }
  });
  const classifier = classifierCategories(flow);
  let layout = 'none';
  let gateQuestion = null;
  let anythingElse = false;
  const screenPops = new Map();
  forEachAction(flow, (key, body) => {
    if (key === 'askForBoolean') {
      layout = 'gate';
      gateQuestion = gateQuestion || spokenText(body.question);
    }
    if (key === 'agenticAnythingElse') anythingElse = true;
    if (key === 'setScreenPop' && isMapping(body.screenPopScript)) {
      const [script, config] = Object.entries(body.screenPopScript)[0] || [];
      const inputs = isMapping(config?.inputs) ? Object.values(config.inputs) : [];
      if (script) screenPops.set(script, { inputs: inputs.length, set: inputs.filter((value) => !(isMapping(value) && value.noValue === true)).length });
    }
  });
  if (anythingElse) layout = 'aae';
  const startActions = Array.isArray(flow.bots) && isMapping(flow.bots[0]?.bot) && Array.isArray(flow.bots[0].bot.actions) ? flow.bots[0].bot.actions : [];
  const greeting = spokenText(startActions.find((item) => actionKey(item) === 'communicate')?.communicate?.communication);
  const fallbackTask = [...tasks.values()].find((task) => /fallback/i.test(String(task.name)));
  const fallback = fallbackTask ? spokenText((fallbackTask.actions || []).find((item) => actionKey(item) === 'communicate')?.communicate?.communication) : null;
  const languages = [...new Set([flow.defaultLanguage, ...(isMapping(flow.supportedLanguages) ? Object.keys(flow.supportedLanguages) : [])].filter((item) => typeof item === 'string'))];
  const memory = isMapping(flow.settingsBotFlow?.conversationAttribute) ? flow.settingsBotFlow.conversationAttribute.name || null : null;
  const queues = [...new Set(routes.filter((route) => route.kind === 'queue').map((route) => route.target))];
  const agents = [...new Set(routes.filter((route) => route.kind === 'ava').map((route) => route.target))];
  const returning = routes.find((route) => ['ava', 'continue', 'task'].includes(route.kind));
  const intentsOf = (category) => (classifier.find((item) => item.name === category)?.intents || []).filter(isMapping).map((item) => item.name);
  const ambiguous = classifier.map((item) => item.name).find((category) => intentsOf(category).length >= 2);

  const calls = [];
  const add = (title, say, expect) => calls.push({ title, say, expect });
  add('Greeting', 'Nothing until the bot asks', greeting ? `"${greeting}", then Navigator asks how it can help.` : 'A greeting, then Navigator asks how it can help.');
  for (const route of routes) {
    const sample = firstSay(testSet, route.category, route.intent);
    add(`Route: ${route.category} / ${route.intent}`, sample ? `"${sample}" (or a paraphrase)` : `A natural request for "${route.intent}"`, `Navigator picks "${route.intent}" without asking again, and ${route.text}.`);
  }
  if (ambiguous) {
    const [first, second] = intentsOf(ambiguous);
    add('Disambiguation', `A request that could be "${first}" or "${second}", then the answer that settles it`, `One clarifying question, then the "${first}" route.`);
  }
  add('Out of scope', 'Something none of the intents covers', `Navigator declines, says what it can help with and asks again (as in text sessions), never a wrong route. If it gives up, the fallback${fallback ? `: "${fallback}"` : ' path.'}`);
  add('Silence at the first question', 'Nothing', 'A reprompt, then the fallback once the no-input limit is reached.');
  add('Noise or mumbling', 'Unclear speech, or background noise only', 'A reprompt or the fallback, never a route.');
  add('Barge-in', 'Start talking during the greeting', 'Note whether the bot stops and listens, or finishes the greeting first.');
  add('Keypad', 'Press a key when Navigator asks', 'Note what happens; Navigator classifies speech, so keys should not route.');
  if (layout === 'gate' && returning) {
    add('Re-entry: yes', `Finish a "${returning.intent}" request, then "yes" and a second request`, `${gateQuestion ? `"${gateQuestion}" ` : 'The anything-else question '}after the first need; Navigator handles the second request.`);
    add('Re-entry: no', `Finish a "${returning.intent}" request, then "no"`, 'The goodbye message, then the bot flow ends.');
    const limit = Number.isInteger(flow.settingsUserInput?.noInputsMax?.lit) ? flow.settingsUserInput.noInputsMax.lit : 3;
    add('Re-entry: silence', `Finish a "${returning.intent}" request, then say nothing`, `A reprompt after each silence, then goodbye on silence number ${limit + 1} (noInputsMax ${limit}).`);
    add('Re-entry: "yes" with the request', `Finish a "${returning.intent}" request, then "yes, and I also need ..." in one turn`, 'The yes/no question keeps only the "yes", so Navigator asks for the request again: check that the caller is asked rather than left waiting, and that the repeated request routes.');
  } else if (layout === 'aae' && returning) {
    const limit = Number.isInteger(flow.settingsUserInput?.noInputsMax?.lit) ? flow.settingsUserInput.noInputsMax.lit : 3;
    add('Re-entry: one question', `Finish a "${returning.intent}" request, then thank the agent`, 'The agent ends without a word and the caller hears one question, "Is there anything else I can help you with today?". A second question right before it means the agent or the loop asks too.');
    add('Re-entry: "yes" with the request', `Finish a "${returning.intent}" request, then "yes, I also need ..." in one turn`, 'Agentic Anything Else routes the second request straight away, without asking for it again.');
    add('Re-entry: "yes" alone', `Finish a "${returning.intent}" request, then just "yes"`, 'Navigator asks what else it can help with, and the next request routes.');
    add('Re-entry: nothing else', `Finish a "${returning.intent}" request, then "no, that's all"`, 'The goodbye message, then the bot flow ends.');
    add('Re-entry: silence', `Finish a "${returning.intent}" request, then say nothing`, `A reprompt that names what Navigator can help with after each silence, then on silence number ${limit + 1} (noInputsMax ${limit}) the fallback task: it should say goodbye, not apologise or hand over, once a need was served.`);
    add('Request inside an agent', `While the "${returning.intent}" agent is finishing, ask for something it does not handle`, 'The agent hands back without answering, Agentic Anything Else asks its question, and the caller says the request again: a request made inside an agent is not carried over.');
    add('Decline before any need', 'Ask for something the flow does not handle, then "no, that\'s all" when Navigator offers what it can do', 'Navigator says a farewell of its own but keeps listening: no output fires. Stay on the line: after the silences, the fallback message must suit a caller who declined.');
  }
  for (const queue of queues) {
    add(`Failed transfer to ${queue}`, `A request that routes to "${queue}" while nobody can take it (for example no agent on queue)`, 'Note what the caller hears; the flow must not return to Navigator after a failed transfer.');
  }
  for (const [script, { inputs, set }] of screenPops) {
    const filled = set
      ? `with the ${set} input(s) the flow sets filled in`
      : `; the flow sets none of its ${inputs} input(s), so they keep the script defaults`;
    add(`Screen pop: ${script}`, 'A request that routes to a queue, answered as the agent', `The agent sees "${script}"${set ? ' ' : ''}${filled}.`);
  }
  for (const language of languages.slice(1)) add(`Language: ${language}`, `The route and out-of-scope calls again, in ${language}`, `Prompts, recognition and routing in ${language}.`);

  const lines = [`# Voice test calls: ${cell(flow.name || 'Navigator flow')}`, ''];
  lines.push(`Generated by gc-architect navigator-voice-checklist on ${date}${source ? ` from ${cell(source)}` : ''}. Use synthetic details only, never real customer data, and note each call's conversation ID.`, '');
  lines.push('## Before calling', '');
  lines.push('- [ ] The flow version under test is published (flow-status), and the inbound call flow that calls it with Call Bot Flow is published too.');
  lines.push('- [ ] A phone number routes to that inbound call flow (gc-call-routing).');
  if (queues.length) lines.push(`- [ ] Someone is on queue for ${queues.map((queue) => `"${cell(queue)}"`).join(', ')}, or you expect the call to wait in queue.`);
  if (agents.length) lines.push(`- [ ] These agentic virtual agents are published: ${agents.map((agent) => `"${cell(agent)}"`).join(', ')} (flow-refs checks this).`);
  if (memory) lines.push(`- [ ] The memory schema "${cell(memory)}" is enabled, so you can read each call's record afterwards.`);
  lines.push(`- [ ] Languages to cover: ${languages.length ? languages.map(cell).join(', ') : 'the flow default'}.`, '');
  lines.push('## Calls', '', '| # | Call | Say | Expect | Result |', '| ---: | --- | --- | --- | --- |');
  calls.forEach((call, position) => lines.push(`| ${position + 1} | ${cell(call.title)} | ${cell(call.say)} | ${cell(call.expect)} |  |`));
  lines.push('', '## After the calls', '');
  lines.push('- [ ] For each conversation ID: the path through the flow (Interactions view or flow-analytics), and the bot turns (botflow-reporting).');
  if (memory) lines.push(`- [ ] The memory record of each call (gc-conversation-schemas, record ID = conversation ID unless the flow sets another): it holds what was said, and no secrets.`);
  lines.push('- [ ] Slow turns: note how long the bot took to answer after the caller stopped speaking, with the conversation ID.');
  lines.push('- [ ] Every wrong route or missed intent: add a synthetic version of the utterance to the test set and run navigator-eval.', '');
  return {
    markdown: lines.join('\n'),
    summary: { layout, routes: routes.length, routesByKind: routes.reduce((counts, route) => ({ ...counts, [route.kind]: (counts[route.kind] || 0) + 1 }), {}), queues, agents, screenPops: [...screenPops.keys()], languages, memory, calls: calls.length },
  };
}

module.exports = { describeBranch, voiceChecklist };
