"""A voice round on disk for the voice fakes (fixtures/voice/voice_kit.py): the bundled main CLI's
run commands, from round-plan to report, reading and writing a round folder the way
vendor/voice-uat/aux-ava-voice-tests/scripts does (shapes from the real round of 2026-12-03:
plan.json, calls/<slot>.json, judge/<slot>.json, scorecard.json). The scorecard is worked out from
the judge files and the scenario files on disk, as lib/scoring.js does, so a test cannot pass on a
canned scorecard that disagrees with what was judged. Every call's transcript and every judge's
evidence, summary and notes carry SPOKEN, a sentence nobody else writes: a record or a printed line
that holds it leaked what was said on a call. Every id is invented."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path

SPOKEN = "Zebra lanterns hum over the quiet harbour at noon."
CALLER = "gpt-live-1.1"
DEFAULT_SECONDS = 60
DEFAULT_JUDGE_USD = 0.094
GOOD_SCORES = dict.fromkeys(
    (
        "clarity",
        "listening",
        "turn_taking",
        "pacing",
        "naturalness",
        "brevity",
        "empathy_tone",
        "confidence",
    ),
    4,
)
# policy.js BASE_THRESHOLDS for the standard voice profile.
THRESHOLDS = {**GOOD_SCORES, "pacing": 3, "brevity": 3, "empathy_tone": 3, "confidence": 3}
LABELS = {"listening": "Listening", "turn_taking": "Turn-taking", "clarity": "Clarity"}
NOT_EXERCISED = {"value": "not exercised", "limit": 15000, "pass": None, "gate": True}
EXERCISED = {"value": 2400, "limit": 15000, "pass": True, "gate": True}
ROUND_COMMANDS = frozenset(
    "suite-validate gc-check round-plan run-round round-stop gc-evidence gc-latency-enrich "
    "evidence-pack round-judge judge-lint score round-persist report".split()
)
# A call's timing as scoring.js keeps it (scorecard.json attempts[].metrics_computed), measured on
# the Genesys trunk recording: the real round's keys, made-up values. Its gap details quote the
# call, as the real ones do, so a figure taken from the wrong place leaks SPOKEN.
RECORDED = {
    "timing_source": "genesys_recording",
    "timing_precision_estimate_ms": 150,
    "gap_definition": "end of caller audio to start of the next AVA prompt on the trunk recording",
    "response_gaps_ms": [1700, 2300],
    "response_gap_details": [{"ms": 1700, "caller_snippet": SPOKEN, "agent_snippet": SPOKEN}],
    "response_gap_p50_ms": 1700,
    "response_gap_p90_ms": 2300,
    "max_dead_air_ms": 2300,
    "first_agent_words_ms": 4400,
    "time_to_first_agent_speech_net_ms": 4400,
    "longest_agent_turn_ms": 11800,
    "longest_agent_turn_source": "genesys_recording",
}
# The same call as the runner measured it live (calls/<slot>.json metrics), the coarser fallback.
LIVE = {
    **RECORDED,
    "timing_source": "live_timeline",
    "timing_precision_estimate_ms": 400,
    "response_gap_p50_ms": 4100,
    "response_gap_p90_ms": 4700,
    "max_dead_air_ms": 4700,
    "longest_agent_turn_ms": 11600,
}
# A call's latency decomposition turns (genesys/<slot>.latency-decomposition.json per_turn): the
# gap split into endpointing, AVA thinking (tools included) and voice start; the last turn is one
# the bundled code marked unreliable (its voice started before Genesys completed the turn).
TURNS = [
    {"customer_perceived_ms": 4600, "endpointing_ms": None, "ava_thinking_ms": 640,
     "ava_tool_ms": 0, "voice_start_ms": 1100, "unreliable_match": False},
    {"customer_perceived_ms": 4200, "endpointing_ms": None, "ava_thinking_ms": 411,
     "ava_tool_ms": 0, "voice_start_ms": 520, "unreliable_match": False},
    {"customer_perceived_ms": 4400, "endpointing_ms": 90, "ava_thinking_ms": 900,
     "ava_tool_ms": 60, "voice_start_ms": -140, "unreliable_match": True,
     "unreliable_reason": SPOKEN},
]  # fmt: skip


# The Genesys authoritative timeline gc-latency-enrich writes for a call
# (genesys/<slot>.recording-timeline.json, genesys-authoritative-timeline.js): the AVA's opening,
# the caller's words, the AVA's answer. The judge quotes the answer at its table turn, as the real
# judge cites "table turn N" and quotes the AVA's words in «» (briefs.js).
ANSWER_TURN = 3
CITED = f"The AVA said «{SPOKEN}» at table turn {ANSWER_TURN} (Genesys 00:09.2)."
ELSEWHERE = "The AVA said «a sentence it never said» at table turn 3 (Genesys 00:09.2)."


def timeline() -> dict:
    """A call's authoritative timeline: what was said on it is SPOKEN, on both sides."""
    rows = [
        {"turn": 1, "who": "ava", "genesys_ms": 3000, "audio_start_ms": 3200,
         "audio_end_ms": 6100, "text": "Hello.", "reporting_turn_index": 1, "ask_result": None,
         "tools": []},
        {"turn": 2, "who": "caller", "genesys_ms": 6900, "audio_start_ms": 6800,
         "audio_end_ms": 8000, "text": SPOKEN, "reporting_turn_index": 2,
         "ask_result": "SuccessCollection"},
        {"turn": ANSWER_TURN, "who": "ava", "genesys_ms": 9200, "audio_start_ms": 9700,
         "audio_end_ms": 12000, "text": SPOKEN, "reporting_turn_index": 2,
         "ask_result": "SuccessCollection", "tools": []},
    ]  # fmt: skip
    return {"authoritative": True, "timeline_unreliable": False, "sequence": rows}


def conversation(slot: str) -> str:
    """The conversation gc-evidence matches to a slot."""
    return f"conv-{slot.lower()}"


@dataclass
class Round:
    """What a faked round does. Each map is keyed by a slot id or a voice scenario id (a slot's own
    entry first): `seconds` a call's live seconds (else 60), `judge_usd` its judge cost (else
    0.094), `verdicts` its assertions' verdicts by assertion id (else pass), `scores` its voice
    scores (else all 4), `gates` its metric gates (else the extra's gate exercised and the others
    not). `placed` the slots run-round completes (None: all), `done` its DONE reason. `no_usage`
    the calls whose file holds `usage: null`; `started` slots the runner log shows started that
    left no call file. `judge_errors` the slots whose judging fails (no judge file; the answer's
    errors[] carries the text, results[] what it cost); `judge_rise`, when set, prices each
    judged call at that many times the dearest judge cost on disk before its round-judge (the
    default when none). `brief_limit` and `model` overwrite what round-plan writes. `recorded`:
    run-round saves each placed call's two-sided recording, as the real runner does
    (live-call-session.js:944-946, recordings/<slot>.live-stereo.wav). `timing` a call's timing
    as the scorecard keeps it (RECORDED's shape), `live` as its call file keeps it (LIVE's) and
    `split` its latency decomposition turns (TURNS's), each written only for the calls named.
    gc-latency-enrich writes each call's Genesys timeline (timeline()) but for the calls in
    `no_timeline`; the judge quotes the AVA's answer where it is (CITED), or for the calls in
    `misquoted` words the AVA never said (ELSEWHERE)."""

    seconds: dict = field(default_factory=dict)
    judge_usd: dict = field(default_factory=dict)
    verdicts: dict = field(default_factory=dict)
    scores: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    placed: Sequence[str] | None = None
    done: str = "all_slots_done"
    no_usage: Sequence[str] = ()
    started: Sequence[str] = ()
    judge_errors: dict = field(default_factory=dict)
    judge_rise: float | None = None
    brief_limit: dict = field(default_factory=dict)
    model: str = CALLER
    recorded: bool = False
    timing: dict = field(default_factory=dict)
    live: dict = field(default_factory=dict)
    split: dict = field(default_factory=dict)
    no_timeline: Sequence[str] = ()
    misquoted: Sequence[str] = ()


# What a recording holds in these tests: a WAV header and a marker no page may carry.
AUDIO = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"recorded-audio-marker" * 8


def _arg(args, flag: str) -> str:
    return args[args.index(flag) + 1]


def _read(path: Path):
    return json.loads(path.read_text()) if path.is_file() else None


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def _required(attempts: int, threshold: float = 0.66) -> int:
    """policy.js requiredPasses."""
    return min(attempts, max(1, ceil(attempts * threshold - 1e-9)))


class RoundOnDisk:
    """The round commands, answered from and written to `workspace`'s suite folders."""

    def __init__(self, workspace: Path, script: Round) -> None:
        self.workspace = workspace
        self.script = script
        self.suite_at_run: dict | None = None  # suite.json as run-round found it
        self.plan_at_run: dict | None = None  # the round's plan.json as run-round found it
        self.judged: list[list[str]] = []  # each round-judge's --slots

    def answer(self, command: str, args: tuple[str, ...]) -> dict:
        return getattr(self, "_" + command.replace("-", "_"))(args)

    def folder(self, args) -> Path:
        return self.workspace / ".ava-lifecycle" / _arg(args, "--slug") / "voice-uat"

    def round_dir(self, args) -> Path:
        return self.folder(args) / "rounds" / _arg(args, "--round")

    def _pick(self, table: dict, slot: dict, default):
        return table.get(slot["slot_id"], table.get(slot["uat_id"], default))

    def _uat(self, args, uat_id: str) -> dict:
        return _read(self.folder(args) / "uats" / f"{uat_id}.json")

    # --- before the calls -----------------------------------------------------------------

    def _suite_validate(self, args) -> dict:
        return {"ok": True, "errors": [], "warnings": []}

    def _gc_check(self, args) -> dict:
        return {"ok": True, "ready": True, "errors": 0, "warnings": 0, "checks": []}

    def _round_plan(self, args) -> dict:
        """round-plan.js: --only picks scenarios in the suite's order; --attempts caps each
        scenario's attempts (Math.min with its policy); the round id is the next free one."""
        folder = self.folder(args)
        suite = _read(folder / "suite.json")
        only = _arg(args, "--only").split(",") if "--only" in args else suite["uats"]
        cap = int(_arg(args, "--attempts")) if "--attempts" in args else 99
        rounds = folder / "rounds"
        round_id = f"R{len(list(rounds.glob('R*'))) + 1:02d}" if rounds.is_dir() else "R01"
        slots = []
        for uat_id in [u for u in suite["uats"] if u in only]:
            uat = self._uat(args, uat_id)
            limit = uat.get("max_call_seconds") or suite["defaults"].get("max_call_seconds") or 300
            attempts = min(cap, uat.get("attempts") or suite["defaults"]["attempts"])
            slots += [
                {
                    "slot_id": f"{uat_id}-A{n}",
                    "uat_id": uat_id,
                    "attempt": n,
                    "max_call_seconds": limit,
                }
                for n in range(1, attempts + 1)
            ]
        plan = {
            "round_id": round_id,
            "ava_version": _arg(args, "--ava-version"),
            "tester": {"vendor": "openai", "model": self.script.model, "call_direction": "dial_in"},
            "lanes": 4,
            "slots": slots,
        }
        _write(rounds / round_id / "plan.json", plan)
        for slot in slots:
            _write(rounds / round_id / "briefs" / f"{slot['slot_id']}.json", self._brief(slot))
        return {"ok": True, "round": round_id, "calls": len(slots), "certifies": False}

    def _brief(self, slot: dict) -> dict:
        """briefs.js compileBrief, what the runner reads of it: the caller's session (its model,
        live-call-session.js sessionBody) and the call's time limit (schedule.max_call_seconds)."""
        limit = self.script.brief_limit.get(slot["slot_id"], slot["max_call_seconds"])
        return {
            "slot_id": slot["slot_id"],
            "session": {"model": self.script.model, "instructions": SPOKEN},
            "tester": {"vendor": "openai", "model": self.script.model},
            "schedule": {"max_call_seconds": limit, "barge_ins": [], "silences": []},
        }

    # --- the calls ------------------------------------------------------------------------

    def _run_round(self, args) -> dict:
        """round-runner.js: a call file per slot that completes, the progress lines, DONE last."""
        round_dir = self.round_dir(args)
        self.suite_at_run = _read(self.folder(args) / "suite.json")
        self.plan_at_run = _read(round_dir / "plan.json")
        round_id = self.plan_at_run["round_id"]
        lines = [f"READY round={round_id} tester=openai mode=dial-in pending_slots=1 lanes=4"]
        log = [{"kind": "ready", "pending": len(self.plan_at_run["slots"]), "lanes": 4}]
        log += [{"kind": "call_start", "slot": s, "mode": "dial_in"} for s in self.script.started]
        placed = 0
        for slot in self.plan_at_run["slots"]:
            if self.script.placed is not None and slot["slot_id"] not in self.script.placed:
                continue
            seconds = self._pick(self.script.seconds, slot, DEFAULT_SECONDS)
            call = self._call(slot, seconds)
            if slot["slot_id"] in self.script.no_usage:
                call["usage"] = None
            _write(round_dir / "calls" / f"{slot['slot_id']}.json", call)
            if self.script.recorded:
                wav = round_dir / "recordings" / f"{slot['slot_id']}.live-stereo.wav"
                wav.parent.mkdir(exist_ok=True)
                wav.write_bytes(AUDIO)
            log.append({"kind": "call_start", "slot": slot["slot_id"], "mode": "dial_in"})
            lines += [
                f"CALL_START {slot['slot_id']} caller=+442079460110",
                f"CALL_END {slot['slot_id']} ended_by=end_of_test stereo=yes duration_s={seconds}",
            ]
            placed += 1
        if self.script.done == "dial_refused":
            lines.append("DIAL_REFUSED status=401 slot=UAT-03-A1 next=doctor --slug <s>")
        lines.append(
            f"DONE round={round_id} reason={self.script.done} completed={placed} "
            f"stereo_saved={placed} next=round-close"
        )
        text = "".join(json.dumps({"at": "2026-12-03T18:21:45Z", **row}) + "\n" for row in log)
        (round_dir / "runner-log.jsonl").write_text(text)
        return {"ok": self.script.done == "all_slots_done", "lines": lines}

    def _call(self, slot: dict, seconds) -> dict:
        live = self._pick(self.script.live, slot, None)
        return {
            "round_id": "R01",
            "slot_id": slot["slot_id"],
            "uat_id": slot["uat_id"],
            "attempt": slot["attempt"],
            "duration_ms": int(seconds * 1000) + 2500,
            "ended_by": "end_of_test",
            "tester": {"vendor": "openai", "model": CALLER, "call_direction": "dial_in"},
            "usage": {"live_seconds": seconds},
            "transcript": [{"speaker": "tester", "text": SPOKEN, "turn": 1}],
            **({"metrics": live} if live is not None else {}),
            "genesys_conversation_id": None,
        }

    def _round_stop(self, args) -> dict:
        (self.round_dir(args) / "STOP").write_text("now")
        return {"ok": True, "message": "STOP file written"}

    # --- after the calls ------------------------------------------------------------------

    def _calls(self, args) -> list[Path]:
        return sorted((self.round_dir(args) / "calls").glob("*.json"))

    def _gc_evidence(self, args) -> dict:
        for path in self._calls(args):
            call = _read(path)
            _write(path, {**call, "genesys_conversation_id": conversation(path.stem)})
        return {"ok": True, "slots_matched": len(self._calls(args)), "slots_unmatched": []}

    def _gc_latency_enrich(self, args) -> dict:
        """gc-latency-enrich.js: each call's latency decomposition, for the calls `split` names,
        and its Genesys timeline, but for the calls `no_timeline` names."""
        for path in self._calls(args):
            call = _read(path)
            if path.stem not in self.script.no_timeline:
                where = path.parents[1] / "genesys" / f"{path.stem}.recording-timeline.json"
                _write(where, timeline())
            turns = self._pick(self.script.split, call, None)
            if turns is not None:
                decomposition = {"advisory_only": True, "model": "dual_vantage", "per_turn": turns}
                where = path.parents[1] / "genesys" / f"{path.stem}.latency-decomposition.json"
                _write(where, decomposition)
        return {"ok": True, "slots": len(self._calls(args)), "dual_leg_pending": []}

    def _evidence_pack(self, args) -> dict:
        """evidence-pack.js buildEvidencePacks: evidence/<slot>.md for each placed call, and the
        index."""
        folder = self.round_dir(args) / "evidence"
        folder.mkdir(parents=True, exist_ok=True)
        for path in self._calls(args):
            (folder / f"{path.stem}.md").write_text(f"# Evidence {path.stem}\n\n{SPOKEN}\n")
        (folder / "INDEX.md").write_text("# Evidence index\n")
        return {"ok": True, "slots": [path.stem for path in self._calls(args)]}

    def _round_judge(self, args) -> dict:
        """unified-audio-judge.js judgeRound: exactly the --slots given, those with a call file.
        Without --slots it would judge every slot of the round, so the fake refuses that."""
        assert "--slots" in args and _arg(args, "--slots"), "round-judge without --slots"
        wanted = _arg(args, "--slots").split(",")
        self.judged.append(wanted)
        round_dir = self.round_dir(args)
        plan = _read(round_dir / "plan.json")
        dearest = self._dearest()
        results, errors = [], []
        for slot in [s for s in plan["slots"] if s["slot_id"] in wanted]:
            if not (round_dir / "calls" / f"{slot['slot_id']}.json").is_file():
                results.append({"slot_id": slot["slot_id"], "ok": False, "skipped": True})
                continue
            cost = self._cost(slot, dearest)
            error = self.script.judge_errors.get(slot["slot_id"])
            if error is not None:
                errors.append({"slot_id": slot["slot_id"], "error": error})
                results.append({"slot_id": slot["slot_id"], "ok": False, "cost_usd": cost})
                continue
            _write(round_dir / "judge" / f"{slot['slot_id']}.json", self._judge(args, slot, cost))
            results.append({"slot_id": slot["slot_id"], "ok": True, "cost_usd": cost})
        total = sum(r.get("cost_usd", 0) for r in results)
        answer = {"ok": not errors, "judged": len(results), "cost_usd": total, "results": results}
        return {**answer, "errors": errors}

    def _dearest(self) -> float:
        """The dearest judge cost on disk in any round, else the default."""
        files = self.workspace.glob(".ava-lifecycle/*/voice-uat/rounds/*/judge/*.json")
        return max((_read(path)["judge_cost_usd"] for path in files), default=DEFAULT_JUDGE_USD)

    def _cost(self, slot: dict, dearest: float) -> float:
        if self.script.judge_rise is not None:
            return self.script.judge_rise * dearest
        return self._pick(self.script.judge_usd, slot, DEFAULT_JUDGE_USD)

    def _judge(self, args, slot: dict, cost: float) -> dict:
        uat = self._uat(args, slot["uat_id"])
        verdicts = self._pick(self.script.verdicts, slot, {})
        scores = {**GOOD_SCORES, **self._pick(self.script.scores, slot, {})}
        cited = ELSEWHERE if slot["slot_id"] in self.script.misquoted else CITED
        when = f"table turn {ANSWER_TURN} (Genesys 00:09.2)"
        quote = cited.split("«")[1].split("»")[0]
        return {
            "slot_id": slot["slot_id"],
            "genesys_conversation_id": conversation(slot["slot_id"]),
            "judged_by": "unified-audio-judge:gpt-realtime-2.1",
            "judge_model": "gpt-realtime-2.1",
            "judge_cost_usd": cost,
            "scores": scores,
            "summary": SPOKEN,
            "issues": [{"dimension": "listening", "severity": "minor", "note": SPOKEN}],
            "highlights": [SPOKEN],
            "below_bar_evidence": [
                {"dimension": key, "quote": f"«{quote}»", "when": when}
                for key, score in scores.items()
                if score < THRESHOLDS[key]
            ],
            "evaluation_reliable": True,
            "assertions": [
                {
                    "id": a["id"],
                    "kind": a["kind"],
                    "verdict": verdicts.get(a["id"], "pass"),
                    "evidence": f"{SPOKEN} {cited}",
                }
                for a in uat["assertions"]
            ],
        }

    def _judge_lint(self, args) -> dict:
        """judge-lint.js lintRoundJudges: a slot with a call and no judge file is missing_judge."""
        round_dir = self.round_dir(args)
        rows = []
        for slot in _read(round_dir / "plan.json")["slots"]:
            called = (round_dir / "calls" / f"{slot['slot_id']}.json").is_file()
            judged = (round_dir / "judge" / f"{slot['slot_id']}.json").is_file()
            errors = [] if judged or not called else ["missing_judge"]
            rows.append({"slot_id": slot["slot_id"], "ok": not errors, "errors": errors})
        failed = [row for row in rows if not row["ok"]]
        return {"ok": not failed, "slots": len(rows), "failed": len(failed), "results": rows}

    def _round_persist(self, args) -> dict:
        return {"ok": True, "totals": {"sent": len(self._calls(args)), "failed": 0}}

    def _report(self, args) -> dict:
        file = self.folder(args) / "report" / "voice-uat-report.html"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("<html>voice report</html>")
        return {"ok": True, "file": str(file), "certified": False}

    # --- the scorecard ----------------------------------------------------------------------

    def _score(self, args) -> dict:
        """scoring.js scoreRound, cut to what the voice modules read: each attempt from its call and
        judge files and its scenario file, each scenario by the pass rule of its attempts."""
        round_dir = self.round_dir(args)
        plan = _read(round_dir / "plan.json")
        attempts = [self._attempt(args, round_dir, slot) for slot in plan["slots"]]
        uats = []
        for uat_id in dict.fromkeys(slot["uat_id"] for slot in plan["slots"]):
            mine = [a for a in attempts if a["uat_id"] == uat_id]
            uats.append(self._uat_verdict(uat_id, mine))
        card = {"round_id": plan["round_id"], "suite_pass": False, "uats": uats}
        _write(round_dir / "scorecard.json", {**card, "attempts": attempts})
        return {"ok": True, "round": plan["round_id"], "suite_pass": False}

    def _attempt(self, args, round_dir: Path, slot: dict) -> dict:
        call = _read(round_dir / "calls" / f"{slot['slot_id']}.json")
        judge = _read(round_dir / "judge" / f"{slot['slot_id']}.json")
        base = {"slot_id": slot["slot_id"], "uat_id": slot["uat_id"], "attempt": slot["attempt"]}
        if call is None:
            return {**base, "status": "not_run", "reasons": ["The call never reached the tester"]}
        # scoring.js measures a call before it looks for its judge file
        timing = self._pick(self.script.timing, slot, None)
        base = {**base, **({"metrics_computed": timing} if timing is not None else {})}
        if judge is None:
            return {**base, "status": "awaiting_judgement", "reasons": []}
        uat = self._uat(args, slot["uat_id"])
        voice = {
            key: {"score": score, "threshold": THRESHOLDS[key], "pass": score >= THRESHOLDS[key]}
            for key, score in judge["scores"].items()
        }
        reasons = [
            f"{LABELS.get(key, key)} {v['score']} < {v['threshold']}"
            for key, v in voice.items()
            if not v["pass"]
        ]
        verdict = {a["id"]: a["verdict"] for a in judge["assertions"]}
        musts = [a for a in uat["assertions"] if a["kind"] == "must"]
        failed = [a for a in musts if verdict[a["id"]] == "fail"]
        reasons += [f"Must {a['id']} fail: {a['text']}" for a in failed]
        gates = self._gates(uat, slot)
        reasons += [f"{key}: {g['value']}" for key, g in gates.items() if g["pass"] is False]
        untried = any(verdict[a["id"]] == "not_exercised" for a in musts)
        status = "fail" if reasons else "incomplete" if untried else "pass"
        assertions = [
            {**a, "verdict": verdict[a["id"]], "evidence": SPOKEN} for a in uat["assertions"]
        ]
        return {
            **base,
            "status": status,
            "reasons": reasons,
            "voice": voice,
            "metric_gates": gates,
            "assertions": assertions,
            "outcome": {"expected": "either", "observed": "contained", "pass": None},
            "summary": SPOKEN,
            "genesys_conversation_id": call["genesys_conversation_id"],
        }

    def _gates(self, uat: dict, slot: dict) -> dict:
        extra = bool((uat.get("source") or {}).get("extra"))
        gate = next((a["metric_gate"] for a in uat["assertions"] if a.get("metric_gate")), None)
        gates = {
            "longest_agent_turn_ms": {"value": 9000, "limit": 30000, "pass": True, "gate": True},
            "barge_in_stop_required": dict(NOT_EXERCISED),
            "reprompt_latency_ms": dict(NOT_EXERCISED),
        }
        if extra and gate:
            gates[gate] = dict(EXERCISED)
        return {**gates, **self._pick(self.script.gates, slot, {})}

    @staticmethod
    def _uat_verdict(uat_id: str, attempts: list[dict]) -> dict:
        """scoring.js uatVerdict: awaiting, then passes against the required number."""
        passes = sum(1 for a in attempts if a["status"] == "pass")
        unfinished = sum(1 for a in attempts if a["status"] in ("incomplete", "not_run"))
        required = _required(len(attempts))
        if any(a["status"] == "awaiting_judgement" for a in attempts):
            status = "awaiting_judgement"
        elif passes >= required:
            status = "pass"
        elif passes + unfinished >= required:
            status = "incomplete"
        else:
            status = "fail"
        top = [{"reason": r, "count": 1} for a in attempts for r in a["reasons"]]
        return {
            "uat_id": uat_id,
            "attempts": len(attempts),
            "passes": passes,
            "required": required,
            "required_round": required,
            "status": status,
            "top_reasons": top,
        }
