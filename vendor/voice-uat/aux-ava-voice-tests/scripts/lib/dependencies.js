'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { SafeError } = require('./scrub');

const SKILL_DIR = path.resolve(__dirname, '..', '..');
const SKILL_NAME = path.basename(SKILL_DIR);
const MANIFEST_PATH = path.join(SKILL_DIR, 'dependencies.json');
const NEEDS = new Set(['required', 'when_used']);
const MAX_SCANNED_FILE_BYTES = 3 * 1024 * 1024;

function loadDependencyManifest(manifestPath = MANIFEST_PATH) {
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const seen = new Set();
  for (const entry of manifest.skills || []) {
    if (!/^[a-z][a-z0-9-]+$/.test(entry.skill || '')) throw new SafeError(`dependencies.json: bad skill name "${entry.skill}".`, 'MANIFEST_INVALID');
    if (seen.has(entry.skill)) throw new SafeError(`dependencies.json: ${entry.skill} is listed twice.`, 'MANIFEST_INVALID');
    if (!NEEDS.has(entry.need)) throw new SafeError(`dependencies.json: ${entry.skill} needs "required" or "when_used".`, 'MANIFEST_INVALID');
    if (entry.need === 'required' && !entry.used_for) throw new SafeError(`dependencies.json: ${entry.skill} has no used_for.`, 'MANIFEST_INVALID');
    if (entry.need === 'when_used' && !entry.when) throw new SafeError(`dependencies.json: ${entry.skill} has no when.`, 'MANIFEST_INVALID');
    seen.add(entry.skill);
  }
  if (!seen.size) throw new SafeError('dependencies.json lists no skills.', 'MANIFEST_INVALID');
  return manifest;
}

/** Sibling skills sit next to this one: the docs run every one of them as <SkillDir>/../<skill>/... */
function skillsRoot(env = process.env) {
  return path.resolve(env.VOICE_UAT_SKILLS_ROOT || path.dirname(SKILL_DIR));
}

function skillDir(name, env = process.env) {
  return path.join(skillsRoot(env), name);
}

function siblingScriptPath(name, env = process.env) {
  return path.join(skillDir(name, env), 'scripts', `${name}.js`);
}

const samePath = (left, right) => path.resolve(left).toLowerCase() === path.resolve(right).toLowerCase();

function otherSkillRoots(workspace, env = process.env) {
  const home = os.homedir();
  const candidates = [
    path.join(home, '.cursor', 'skills'),
    path.join(home, '.agents', 'skills'),
    path.join(home, '.claude', 'skills'),
    ...(workspace ? [path.join(workspace, '.cursor', 'skills'), path.join(workspace, '.agents', 'skills')] : []),
  ];
  const main = skillsRoot(env);
  return candidates.filter((dir, index) => !samePath(dir, main) && candidates.findIndex((other) => samePath(other, dir)) === index);
}

function scriptsText(dir) {
  const chunks = [];
  const walk = (current, depth) => {
    if (depth > 3 || !fs.existsSync(current)) return;
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      if (entry.name === 'node_modules' || entry.name.startsWith('.')) continue;
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full, depth + 1);
      else if (/\.(c|m)?js$/.test(entry.name) && fs.statSync(full).size <= MAX_SCANNED_FILE_BYTES) chunks.push(fs.readFileSync(full, 'utf8'));
    }
  };
  walk(path.join(dir, 'scripts'), 0);
  return chunks.join('\n');
}

const featurePattern = (token) => new RegExp(`(^|[^A-Za-z0-9-])${token.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![A-Za-z0-9-])`, 'm');

/** One dependency: ok, missing, elsewhere (installed but not next to this skill) or outdated. */
function checkSkill(entry, { root, others, deep }) {
  const dir = path.join(root, entry.skill);
  const row = {
    skill: entry.skill,
    need: entry.need,
    status: 'ok',
    ...(entry.used_for ? { used_for: entry.used_for } : {}),
    ...(entry.when ? { when: entry.when } : {}),
    ...(entry.via ? { via: entry.via } : {}),
  };
  if (!fs.existsSync(path.join(dir, 'SKILL.md'))) {
    const foundAt = others.map((other) => path.join(other, entry.skill)).filter((candidate) => fs.existsSync(path.join(candidate, 'SKILL.md')));
    return { ...row, status: foundAt.length ? 'elsewhere' : 'missing', expected_at: dir, ...(foundAt.length ? { found_at: foundAt } : {}) };
  }
  const missingFiles = (entry.files || []).filter((file) => !fs.existsSync(path.join(dir, file)));
  if (missingFiles.length) return { ...row, status: 'outdated', expected_at: dir, missing_files: missingFiles };
  if (deep && entry.features?.length) {
    const text = scriptsText(dir);
    const missingFeatures = entry.features.filter((token) => !featurePattern(token).test(text));
    if (missingFeatures.length) return { ...row, status: 'outdated', expected_at: dir, missing_features: missingFeatures };
  }
  return row;
}

function actionFor(row) {
  if (row.status === 'missing') return `install it at ${row.expected_at}`;
  if (row.status === 'elsewhere') return `it is installed at ${row.found_at[0]}, but this skill runs it from ${row.expected_at}: move or copy the folder there`;
  const gaps = [...(row.missing_files || []), ...(row.missing_features || []).map((token) => `"${token}"`)];
  return `the installed copy is older than this skill needs (no ${gaps.join(', ')}): update it`;
}

const purpose = (row) => row.used_for || `needed when ${row.when}`;
const STATUS_WORDS = Object.freeze({ missing: 'not installed', elsewhere: 'in the wrong folder', outdated: 'out of date' });

function dependencyMessage({ blocking, later, root, installHint, total }) {
  const list = (rows) => rows.map((row) => `${row.skill} (${STATUS_WORDS[row.status]}; ${purpose(row)})`).join('; ');
  if (blocking.length) {
    return `Stop: ${blocking.length} required skill${blocking.length === 1 ? ' is' : 's are'} not ready: ${list(blocking)}. ${installHint} Skills folder: ${root}. Do not continue until deps reports ok.`;
  }
  if (later.length) {
    return `All required skills are ready. Needed only on one path, not ready yet: ${list(later)}. Tell the user now; if the workflow reaches that path, stop until it is installed.`;
  }
  return `All ${total} skills this skill relies on are installed next to it in ${root}.`;
}

/** The full check behind deps and doctor. deep also scans the sub-commands this skill calls. */
function checkDependencies({ workspace = process.cwd(), deep = true, env = process.env, manifest = loadDependencyManifest(), searchRoots = null } = {}) {
  const root = skillsRoot(env);
  const others = searchRoots || otherSkillRoots(workspace, env);
  const results = manifest.skills.map((entry) => checkSkill(entry, { root, others, deep }));
  const describe = (row) => ({ skill: row.skill, status: row.status, ...(row.used_for ? { used_for: row.used_for } : { when: row.when }), action: actionFor(row) });
  const blocking = results.filter((row) => row.need === 'required' && row.status !== 'ok');
  const later = results.filter((row) => row.need === 'when_used' && row.status !== 'ok');
  const count = (need) => ({ total: results.filter((row) => row.need === need).length, ready: results.filter((row) => row.need === need && row.status === 'ok').length });
  return {
    ok: blocking.length === 0,
    stop: blocking.length > 0,
    message: dependencyMessage({ blocking, later, root, installHint: manifest.install_hint || '', total: results.length }),
    skills_root: root,
    required: count('required'),
    when_used: count('when_used'),
    blocking: blocking.map(describe),
    later: later.map(describe),
    skills: results.map((row) => ({ skill: row.skill, need: row.need, status: row.status })),
    not_dependencies: (manifest.not_dependencies || []).map((entry) => entry.skill),
  };
}

function requiredSkillNames(manifest = loadDependencyManifest()) {
  return manifest.skills.filter((entry) => entry.need === 'required').map((entry) => entry.skill);
}

/** Refuses a command whose skills are not ready (fast: folders and files only). */
function requireSkills(names, { command = null, workspace = process.cwd(), env = process.env, manifest = loadDependencyManifest(), searchRoots = null } = {}) {
  const root = skillsRoot(env);
  const others = searchRoots || otherSkillRoots(workspace, env);
  const unknown = names.filter((name) => !manifest.skills.some((entry) => entry.skill === name));
  if (unknown.length) throw new SafeError(`Not declared in dependencies.json: ${unknown.join(', ')}.`, 'MANIFEST_INVALID');
  const problems = manifest.skills
    .filter((entry) => names.includes(entry.skill))
    .map((entry) => checkSkill(entry, { root, others, deep: false }))
    .filter((row) => row.status !== 'ok');
  if (!problems.length) return;
  const detail = problems.map((row) => `${row.skill} is ${STATUS_WORDS[row.status]} (${purpose(row)}): ${actionFor(row)}`).join('; ');
  throw new SafeError(`Stopped${command ? ` before ${command}` : ''}: ${detail}. ${SKILL_NAME} cannot continue until ${problems.length === 1 ? 'it is' : 'they are'} ready. Tell the user, then run deps once installed.`, 'SKILL_MISSING');
}

module.exports = {
  MANIFEST_PATH,
  checkDependencies,
  loadDependencyManifest,
  requireSkills,
  requiredSkillNames,
  siblingScriptPath,
  skillDir,
  skillsRoot,
};
