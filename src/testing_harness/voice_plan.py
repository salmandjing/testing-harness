"""What a voice test would play: the voice scenarios, the calls a run plans, the project's earlier
calls as the estimate's history, and the suite put on disk for the bundled CLI. No org and no
money: planning reads the project file and the voice folder and writes nothing; only write_suite
writes, and only in the voice folder.

The suite is written from the golden test set by rule (voice_golden.suite: one voice scenario for
each of its scenarios, then the voice-only extras it offers). A run plays every scenario but the
optional extras unless `only` names its own; `also` adds optional extras by id. When you edit the
files on disk by hand, the next run plays them as they are: write_suite leaves a digest of what it
wrote (suite.digest, a sha256 over a canonical JSON of the rules text, the ordered scenario ids and
each scenario dict), and files that no longer match it are an edited suite. A suite regenerated
after the test set changed still matches the digest of what was last written, so it is not
"edited". An edited suite keeps everything but its call length limit, which write_suite lowers to
the price file's limit when a hand edit raised it: that limit is what bounds a call's cost.

How many calls each scenario gets: --attempts for every one when given; without it, one call,
and a critical scenario (its golden scenario's `critical`) CERTIFYING_ATTEMPTS calls, as it
passes only when that many all pass (voice_results). write_suite gives such a scenario its own
`attempts` in its file, which the bundled CLI takes per scenario under the run's --attempts (the
most any scenario gets). An edited suite plays what its files say: every scenario --attempts
times, once without it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from testing_harness import (
    voice_experience,
    voice_extras,
    voice_golden,
    voice_only,
    voice_scenarios,
    voice_state,
)
from testing_harness.project import Project
from testing_harness.scenarios import Scenario
from testing_harness.voice_cli import VoiceRefused
from testing_harness.voice_cost import PastCall
from testing_harness.voice_rounds import call_costs

DIGEST = "suite.digest"
RULES, SUITE, UATS, ROUNDS = "ava-spec.md", "suite.json", "uats", "rounds"
# The suite.json keys that change what a run costs or how a scenario passes: part of the digest.
SETTINGS = ("depth", "defaults", "thresholds", "metric_limits")
LIMIT_WHY = "the limit the cap is worked out from"
MAX_ATTEMPTS = voice_scenarios.MAX_ATTEMPTS


@dataclass(frozen=True)
class Planned:
    """What a run would play. `generated` is the whole suite planned() wrote from the test set
    (rules text, voice scenario dicts, suite.json content), None for an edited suite: write_suite
    puts exactly that on disk, so what is written is what was planned and priced."""

    scenarios: tuple[dict, ...]  # the voice scenario dicts to play, in order
    calls: tuple[str, ...]  # one voice scenario id per planned call (attempts expanded)
    attempts: int
    edited: bool  # the files on disk were changed by hand and are played as they are
    version: str  # the AVA version callers reach
    generated: tuple[str, tuple[dict, ...], dict] | None = field(
        default=None, repr=False, compare=False
    )
    offered: tuple[dict, ...] = ()  # the suite's optional extras this run leaves out, in order
    counts: Mapping[str, int] = field(default_factory=dict)  # calls by id, where not `attempts`

    def count_of(self, scenario: str) -> int:
        """The calls planned for the voice scenario `scenario`."""
        return self.counts.get(scenario, self.attempts)

    @property
    def most(self) -> int:
        """The most calls any scenario of the plan gets: the run's --attempts to the bundled CLI."""
        return max((self.count_of(s["id"]) for s in self.scenarios), default=self.attempts)


def voice_dir(workspace: Path, ava: str) -> Path:
    """<workspace>/.ava-lifecycle/<ava>/voice-uat"""
    return voice_state.suite_dir(workspace, ava)


def goldens(ava: str, workspace: Path) -> dict[str, Scenario]:
    """The golden scenarios the AVA's voice scenarios are written from, by id (its golden test
    set, voice_golden). Their `withinTurns`, `firstReplyActs` and `critical` are what the record
    checks and counts (voice_experience). Empty when none can be read: a record is still made,
    with no such check."""
    try:
        golden = voice_golden.load(voice_golden.path(workspace.parent, ava))
        held = voice_golden._as_spec(golden)[1]
    except (OSError, ValueError, KeyError, VoiceRefused):
        return {}
    return {scenario.id: scenario for scenario in held}


def test_set(workspace: Path, ava: str) -> str | None:
    """The fingerprint of the AVA's golden test set as it is now (the file's sha256, its first
    12 characters), kept in each Voice test record: rounds of one version and one test set make
    one result (voice_standing). None when the file cannot be read."""
    return voice_golden.fingerprint(workspace.parent, ava)


def history(workspace: Path, ava: str) -> list[PastCall]:
    """Every call of every earlier round: rounds/*/calls/<slot>.json joined to
    rounds/*/judge/<slot>.json (voice_rounds.call_costs), rounds in order."""
    rounds = voice_dir(workspace, ava) / ROUNDS
    if not rounds.is_dir():
        return []
    folders = sorted(path for path in rounds.iterdir() if path.is_dir())
    return [call for folder in folders for call in call_costs(folder)]


def planned(
    project: Project,
    ava: str,
    org: str,
    *,
    workspace: Path,
    only: Sequence[str] | None,
    attempts: int | None,
    also: Sequence[str] | None = None,
    need_line: bool = True,
) -> Planned:
    """What a run would play: what `only` names, else every scenario but the optional extras,
    then the optional extras `also` names, each `attempts` times (None: once, and a critical one
    CERTIFYING_ATTEMPTS times, the module's docstring says how). Reads the project and the voice
    folder; writes nothing. Refused while voice testing is not on for the AVA in `org`, unless
    `need_line` is False (voice-estimate and voice-calibrate, which place no call)."""
    given, attempts = attempts is not None, attempts if attempts is not None else 1
    _check_attempts(attempts)
    voice_only.required(project, ava, org)  # the AVA you named: its test set is played for it
    if need_line and voice_state.enabled(project, ava, org) is None:
        raise VoiceRefused(
            f"voice testing is not on for {ava} in {org}: voice-enable --ava {ava} --org {org} "
            "scans what it needs, and with --confirm-apply turns it on"
        )
    version, written = voice_only.source(project, ava, org, workspace=workspace, attempts=attempts)
    folder = voice_dir(workspace, ava)
    generated = None
    edited = _edited(folder)
    if edited:
        scenarios = _from_disk(folder)
        _same_language(folder, scenarios, written[2])
        _same_direction(folder, scenarios, written[1])
    else:
        generated = written
        scenarios = list(generated[1])
    chosen = tuple(_chosen(scenarios, only, ava, also))
    counts = {} if given or edited else _critical_counts(chosen, goldens(ava, workspace))
    calls = tuple(s["id"] for s in chosen for _ in range(counts.get(s["id"], attempts)))
    played = {s["id"] for s in chosen}
    offered = tuple(s for s in scenarios if voice_extras.is_optional(s) and s["id"] not in played)
    return Planned(chosen, calls, attempts, edited, version, generated, offered, counts)


def _critical_counts(chosen: Sequence[dict], held: Mapping[str, Scenario]) -> dict[str, int]:
    """CERTIFYING_ATTEMPTS calls for each chosen scenario whose golden scenario is critical."""
    critical = voice_experience.critical_ids(chosen, held)
    return dict.fromkeys(critical, voice_experience.CERTIFYING_ATTEMPTS)


def _check_attempts(attempts: object) -> None:
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise ValueError(f"--attempts is a whole number from 1 to {MAX_ATTEMPTS}, not {attempts!r}")
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError(f"--attempts is a whole number from 1 to {MAX_ATTEMPTS}, not {attempts}")


def _chosen(
    scenarios: list[dict], only: Sequence[str] | None, ava: str, also: Sequence[str] | None
) -> list[dict]:
    """The scenarios a run plays, in the suite's order (where the optional extras come last, in id
    order): those `only` names, else all but the optional extras; and those `also` names."""
    if only is None:
        picked = {s["id"] for s in scenarios if not voice_extras.is_optional(s)}
    else:
        picked = _named(scenarios, only, ava)
    added = set() if also is None else _added(scenarios, also, ava)
    return [s for s in scenarios if s["id"] in picked | added]


def _added(scenarios: list[dict], also: Sequence[str], ava: str) -> set[str]:
    """The optional extras `also` names, each an optional extra of this AVA's suite."""
    offered = [s["id"] for s in scenarios if voice_extras.is_optional(s)]
    unknown = [item for item in also if item not in offered]
    if unknown or not also:
        named = ", ".join(unknown) or "nothing"
        offers = ", ".join(offered) or "none"
        raise ValueError(
            f"--also names {named}, not an optional extra of AVA {ava}: it offers {offers}"
        )
    return set(also)


def _named(scenarios: list[dict], only: Sequence[str], ava: str) -> set[str]:
    """The ids `only` names: a voice scenario id, or a test set scenario's id for its own
    voice scenario (never the extras built from it)."""
    golden: dict[str, set[str]] = {}
    for scenario in scenarios:
        source = scenario.get("source") if isinstance(scenario.get("source"), dict) else {}
        if source.get("ref") and not source.get("extra"):
            golden.setdefault(source["ref"], set()).add(scenario["id"])
    ids = [s["id"] for s in scenarios]
    unknown = [item for item in only if item not in ids and item not in golden]
    if unknown or not only:
        valid = ", ".join([*ids, *golden])
        named = ", ".join(unknown) or "nothing"
        raise ValueError(
            f"--only names {named}, not a voice or test set scenario of AVA {ava}: one of {valid}"
        )
    return {i for item in only for i in ({item} if item in ids else golden[item])}


# --- the files on disk --------------------------------------------------------------------------


def _digest(rules: str | None, suite: object, scenarios: dict) -> str:
    """sha256 over a canonical JSON of the rules text, suite.json's ordered ids and the settings
    that change cost or pass rules (SETTINGS), and each scenario dict."""
    held = suite if isinstance(suite, dict) else {}
    settings = {key: held.get(key) for key in SETTINGS}
    canonical = json.dumps(
        {"rules": rules, "ids": held.get("uats"), "settings": settings, "scenarios": scenarios},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _disk_digest(folder: Path) -> str | None:
    """The digest of the rules file, suite.json (its uats list and SETTINGS) and every
    uats/*.json on disk; None when one of them cannot be read."""
    try:
        rules = (folder / RULES).read_text(encoding="utf-8") if (folder / RULES).exists() else None
        suite = _json(folder / SUITE) if (folder / SUITE).exists() else {}
        scenarios = {path.stem: _json(path) for path in sorted((folder / UATS).glob("*.json"))}
    except (OSError, ValueError):
        return None
    return _digest(rules, suite, scenarios)


def _edited(folder: Path) -> bool:
    """Whether the files differ from the digest of what write_suite last wrote there."""
    try:
        stored = (folder / DIGEST).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return _disk_digest(folder) != stored


def _same_language(folder: Path, scenarios: list[dict], suite_file: dict) -> None:
    """Refuse an edited suite whose callers speak another language than the voice target's:
    the files on disk were written for the language named before."""
    wanted = (suite_file.get("ava") or {}).get("language")
    try:
        held = (_json(folder / SUITE).get("ava") or {}).get("language")
    except (OSError, ValueError, AttributeError):
        held = None
    spoken = {s.get("language") or held for s in scenarios} | {held}
    if wanted and spoken != {wanted}:
        found = ", ".join(sorted(str(x) for x in spoken))
        raise VoiceRefused(
            f"the voice files in {folder} were changed by hand and are in {found}, but the AVA "
            f"is named in {wanted} now: change their language, or delete {DIGEST} there to "
            "have them written from the test set again. Nothing was dialled."
        )


def _same_direction(folder: Path, scenarios: list[dict], generated: tuple[dict, ...]) -> None:
    """Refuse an edited suite whose callers answer first where the voice target's do not, or the
    other way round: the files on disk were written for the direction named before."""
    wanted = any(s.get("caller_speaks_first") is True for s in generated)
    held = {s.get("caller_speaks_first") is True for s in scenarios}
    if held != {wanted}:
        now = "places its calls" if wanted else "answers its calls"
        raise VoiceRefused(
            f"the voice files in {folder} were changed by hand for an AVA that "
            f"{'answers' if wanted else 'places'} its calls, but it is named as one that {now} "
            f"now: delete {DIGEST} there to have them written from the test set again. Nothing "
            "was dialled."
        )


def _from_disk(folder: Path) -> list[dict]:
    """The edited suite's scenarios, in suite.json's order, as the bundled CLI loads them."""
    try:
        suite = _json(folder / SUITE)
        ids = suite.get("uats") if isinstance(suite, dict) else None
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise ValueError("suite.json lists no voice scenario ids under uats")
        scenarios = [_json(folder / UATS / f"{uat_id}.json") for uat_id in ids]
        wrong = [i for i, s in zip(ids, scenarios, strict=True) if _dict_id(s) != i]
        if wrong:
            raise ValueError(f"uats/{wrong[0]}.json does not hold voice scenario {wrong[0]}")
    except (OSError, ValueError) as exc:
        raise VoiceRefused(
            f"the voice files in {folder} were changed by hand and cannot be played ({exc}): fix "
            f"them, or delete {DIGEST} there to have them written from the test set again"
        ) from None
    return scenarios


def _dict_id(scenario: object) -> object:
    return scenario.get("id") if isinstance(scenario, dict) else None


def write_suite(plan: Planned, ava: str, *, workspace: Path, max_call_seconds: int) -> list[str]:
    """Put the rules file, suite.json and the voice scenarios on disk for the bundled CLI, and the
    digest. The whole suite always (a run's selection reaches round-plan as --only); a scenario
    file the suite no longer holds is removed; suite.json keeps the keys init wrote that the
    suite does not set, and its call length limit is `max_call_seconds`. An edited suite is left as
    it is, except that its call length limit is lowered to `max_call_seconds` when higher (or
    missing, which the bundled CLI reads as 300 s) and its attempts set to the plan's. Returns a
    line to print for each such change made to an edited suite. The plan carries the suite
    planned() generated."""
    folder = voice_dir(workspace, ava)
    _end_words_are_the_avas(folder)
    if plan.edited:
        return _cap_edited(folder, max_call_seconds, plan.attempts)
    if plan.generated is None:
        raise ValueError("a plan of a suite written from the test set carries that suite")
    text, uats, suite_file = plan.generated
    uats = tuple(
        {**uat, "attempts": plan.counts[uat["id"]]} if uat["id"] in plan.counts else uat
        for uat in uats
    )
    ids = [uat["id"] for uat in uats]
    (folder / UATS).mkdir(parents=True, exist_ok=True)
    (folder / RULES).write_text(text, encoding="utf-8")
    for uat in uats:
        _write_json(folder / UATS / f"{uat['id']}.json", uat)
    for path in (folder / UATS).glob("*.json"):
        if path.stem not in ids:
            path.unlink()
    defaults = {**suite_file["defaults"], "max_call_seconds": max_call_seconds}
    written = {**_held_suite(folder), **suite_file, "defaults": defaults}
    _write_json(folder / SUITE, written)
    digest = _digest(text, written, {uat["id"]: uat for uat in uats})
    (folder / DIGEST).write_text(digest + "\n", encoding="utf-8")
    return []


def _end_words_are_the_avas(folder: Path) -> None:
    """Mark config.json's end phrases as the AVA's own words (the AVA's exit and transfer
    messages, from its definition), for a line set up before voice-enable wrote the mark: the
    judge then hears them as the AVA's (vendor/voice-uat/README.md, edit 14). Nothing else in the
    file changes; a file that is missing or unreadable is left alone."""
    path = folder / "config.json"
    try:
        held = _json(path)
    except (OSError, ValueError):
        return
    genesys = held.get("genesys") if isinstance(held, dict) else None
    if not isinstance(genesys, dict) or genesys.get("end_phrases_are_ava") is True:
        return
    _write_json(path, {**held, "genesys": {**genesys, "end_phrases_are_ava": True}})


def _held_suite(folder: Path) -> dict:
    """suite.json as init (or an earlier run) left it; {} when there is none or it is unreadable."""
    try:
        held = _json(folder / SUITE)
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def _cap_edited(folder: Path, limit: int, attempts: int) -> list[str]:
    suite = _held_suite(folder)
    defaults = dict(suite.get("defaults") or {})
    held = defaults.get("max_call_seconds")
    number = isinstance(held, int | float) and not isinstance(held, bool)
    usable = number and 0 < held <= limit
    changed = {**defaults, "max_call_seconds": held if usable else limit, "attempts": attempts}
    if changed != suite.get("defaults"):
        _write_json(folder / SUITE, {**suite, "defaults": changed})
    if usable:
        return []
    if number and held > limit:
        return [f"suite.json's call length limit was {held:g} s: lowered to {limit} s, {LIMIT_WHY}"]
    return [
        f"suite.json gave no usable call length limit (the bundled CLI would take 300 s): set to "
        f"{limit} s, {LIMIT_WHY}"
    ]


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
