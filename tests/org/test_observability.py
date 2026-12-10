"""The org-wide observability reads: a flow execution's history, the execution settings, the
org's limits and the busiest minute of AVA turns; and the read-only seam under them."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
import pytest

from testing_harness.org.config import load_config
from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.observability import AVA_AGGREGATES, LiveObservabilityApi
from testing_harness.org.tools.observability import (
    run_get_ava_turn_peak,
    run_get_execution_settings,
    run_get_flow_execution,
    run_get_limits,
)
from testing_harness.org.wiring import (
    _run_get_ava_turn_peak,
    _run_get_execution_settings,
    _run_get_flow_execution,
    _run_get_limits,
)

NOW = datetime(2026, 11, 17, 20, 0, tzinfo=UTC)


def _run(coro):
    return asyncio.run(coro)


def test_the_live_seam_refuses_any_post_but_its_read_only_queries():
    api = LiveObservabilityApi(client=None)  # never reached: refused before any request
    with pytest.raises(ValueError, match="not a read-only query endpoint"):
        _run(api._query("/api/v2/flows", {}))


@dataclass
class _FakeExecutionApi:
    """Architect's execution history: the instance lands after `lands_after` asks, its job
    finishes after `job_polls` status reads, and each file downloads as `files` gives it."""

    lands_after: int = 0
    job_polls: int = 0
    files: dict = field(default_factory=dict)
    missing_jobs: int = 0  # jobs whose only file is a 404: the execution is not written yet
    failed_status: str | None = None  # each file fails with this status instead (Genesys: text)
    asks: int = 0
    polls: int = 0
    level: str = "All"
    enabled: bool = True
    flow_levels: dict = field(default_factory=dict)

    async def start_execution_job(self, instance_id: str) -> dict:
        self.asks += 1
        if self.asks <= self.lands_after:
            raise GenesysApiError(404, "not.found", "no such instance")
        if self.job_polls:
            return {"id": "job-1", "jobState": "Running", "entities": []}
        return {"id": "job-1", "jobState": "Success", "entities": self._entities()}

    async def execution_job(self, job_id: str) -> dict:
        self.polls += 1
        if self.polls < self.job_polls:
            return {"id": job_id, "jobState": "Running", "entities": []}
        return {"id": job_id, "jobState": "Success", "entities": self._entities()}

    def _entities(self) -> list[dict]:
        if self.asks <= self.lands_after + self.missing_jobs:
            return [{"id": "f-0", "failed": True, "statusCode": "404"}]  # as Genesys sends it
        if self.failed_status is not None:
            return [
                {"id": name, "failed": True, "statusCode": self.failed_status}
                for name in self.files
            ]
        return [{"id": name, "downloadUri": f"https://files.example/{name}"} for name in self.files]

    async def download(self, uri: str) -> dict:
        return self.files[uri.rsplit("/", 1)[1]]

    async def execution_data_setting(self) -> dict:
        return {"enabled": self.enabled}

    async def default_log_level(self) -> dict:
        return {"logLevelCharacteristics": {"level": self.level}}

    async def flow_log_level(self, flow_id: str) -> dict:
        if flow_id not in self.flow_levels:
            raise GenesysApiError(404, "not.found", "no override")
        return {"logLevelCharacteristics": {"level": self.flow_levels[flow_id]}}


FLOW_FILE = {
    "flow": {
        "flowType": "bot",
        "flowVersion": "2.0",
        "executionInfo": {"logLevel": "all"},
        "isTruncated": False,
        "execution": [{"startedFlow": {"dateTime": "x"}}],
    }
}


def _execution(api: _FakeExecutionApi, **kwargs) -> tuple[dict, list[float]]:
    sleeps: list[float] = []
    clock = iter(range(0, 1000, 2))

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    out = _run(
        run_get_flow_execution(
            api,
            instance_id="s-1",
            sleep=sleep,
            monotonic=lambda: float(next(clock)),
            **kwargs,
        )
    )
    return out, sleeps


def test_a_flow_execution_comes_back_as_each_flows_steps():
    out, _ = _execution(_FakeExecutionApi(files={"f-1": FLOW_FILE}))
    assert out["found"] is True
    assert out["flows"] == [
        {
            "flowType": "bot",
            "flowVersion": "2.0",
            "logLevel": "all",
            "isTruncated": False,
            "execution": [{"startedFlow": {"dateTime": "x"}}],
        }
    ]


def test_an_execution_still_landing_is_asked_for_again_and_its_job_waited_for():
    api = _FakeExecutionApi(lands_after=2, job_polls=2, files={"f-1": FLOW_FILE})
    out, sleeps = _execution(api, wait_seconds=30)
    assert out["found"] is True and (api.asks, api.polls) == (3, 2)
    assert sleeps == [2.0, 2.0, 2.0, 2.0]


def test_a_job_that_finds_no_file_yet_is_asked_for_again_until_it_lands():
    # Genesys answers an execution it has not written yet (the session is still open, or ended a
    # moment ago) with a finished job whose only file failed with a 404, not with a 404.
    api = _FakeExecutionApi(missing_jobs=2, files={"f-1": FLOW_FILE})
    out, sleeps = _execution(api, wait_seconds=30)
    assert out["found"] is True and len(out["flows"]) == 1
    assert api.asks == 3 and sleeps == [2.0, 2.0]


def test_an_execution_only_ever_answered_with_a_missing_file_is_not_found():
    out, _ = _execution(
        _FakeExecutionApi(missing_jobs=99, files={"f-1": FLOW_FILE}), wait_seconds=6
    )
    assert out == {"instanceId": "s-1", "found": False}


def test_a_file_that_failed_for_another_reason_is_reported_not_taken_for_missing():
    api = _FakeExecutionApi(failed_status="403", files={"f-1": FLOW_FILE})
    out, sleeps = _execution(api, wait_seconds=30)
    assert out["found"] is True and out["flows"] == [] and sleeps == []
    assert out["failedFiles"] == [{"id": "f-1", "statusCode": "403"}]


def test_an_execution_that_never_landed_is_not_found():
    out, _ = _execution(_FakeExecutionApi(lands_after=99), wait_seconds=6)
    assert out == {"instanceId": "s-1", "found": False}


def test_the_settings_say_whether_executions_are_recorded_and_at_which_level():
    api = _FakeExecutionApi(level="All", flow_levels={"bot-2": "Base"})
    out = _run(run_get_execution_settings(api, flow_ids=["bot-1", "bot-2"]))
    assert out == {
        "enabled": True,
        "defaultLevel": "All",
        "flows": {"bot-1": None, "bot-2": "Base"},
    }


def test_a_download_must_be_a_presigned_https_link():
    api = LiveObservabilityApi(client=None, http=None)
    with pytest.raises(ValueError, match="presigned https"):
        _run(api.download("http://files.example/f-1"))


@pytest.mark.parametrize("status", [403, 404, 500])
def test_a_download_that_fails_never_carries_its_signed_link_into_the_error(status):
    # The link is signed: whoever holds it can read the file, so no error may quote it.
    link = "https://files.example/f-1?X-Amz-Signature=abc123&X-Amz-Credential=key"
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(status, text="denied"))
    )
    api = LiveObservabilityApi(client=None, http=http)
    with pytest.raises(GenesysApiError) as raised:
        _run(api.download(link))
    assert raised.value.status == status and raised.value.code == "download-failed"
    for part in ("X-Amz", "abc123", "files.example"):
        assert part not in str(raised.value)
        assert part not in str(raised.value.__cause__) and part not in str(raised.value.__context__)


def test_wiring_get_flow_execution_over_transport():
    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if path == "/api/v2/flows/instances/s-1":
            assert request.url.params["expand"] == "bots,dataActions"
            entity = {"id": "f-1", "downloadUri": "https://files.example/f-1"}
            return httpx.Response(
                200, json={"id": "j", "jobState": "Success", "entities": [entity]}
            )
        if request.url.host == "files.example":
            assert "authorization" not in request.headers  # presigned: no bearer token
            return httpx.Response(200, json=FLOW_FILE)
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(_run_get_flow_execution(cfg, http, instance_id="s-1"))
    assert out["found"] is True and out["flows"][0]["flowVersion"] == "2.0"


@dataclass
class _FakeLimitsApi:
    """The limits API: each namespace's limits as the org has them, and as Genesys ships them."""

    values: dict = field(default_factory=dict)
    defaults: dict = field(default_factory=dict)
    asked: list = field(default_factory=list)

    async def limits(self, namespace: str) -> dict:
        self.asked.append(namespace)
        return _entities(self.values.get(namespace, {}))

    async def limit_defaults(self, namespace: str) -> dict:
        return _entities(self.defaults.get(namespace, {}))


def _entities(limits: dict) -> dict:
    return {"entities": [{"key": key, "value": value} for key, value in limits.items()]}


AVA_LIMITS = {"session.turn.requests.per.minute": 200.0, "agents.max": 400.0}
CLASSIFIER = "agentic.intent.classifier"


def test_each_limit_comes_back_as_the_org_has_it_and_as_genesys_ships_it():
    api = _FakeLimitsApi(
        values={
            "agentic.virtual.agents": AVA_LIMITS,
            CLASSIFIER: {"runtime.llm.requests.per.minute": 60.0},
        },
        defaults={
            "agentic.virtual.agents": AVA_LIMITS,
            CLASSIFIER: {"runtime.llm.requests.per.minute": 20.0},
        },
    )
    names = [
        "agentic.virtual.agents/session.turn.requests.per.minute",
        f"{CLASSIFIER}/runtime.llm.requests.per.minute",
        "agentic.virtual.agents/no.such.limit",
    ]
    out = _run(run_get_limits(api, names=names))
    assert out["limits"] == [
        {
            "namespace": "agentic.virtual.agents",
            "key": "session.turn.requests.per.minute",
            "value": 200.0,
            "default": 200.0,
        },
        {
            "namespace": CLASSIFIER,
            "key": "runtime.llm.requests.per.minute",
            "value": 60.0,
            "default": 20.0,
        },
        {
            "namespace": "agentic.virtual.agents",
            "key": "no.such.limit",
            "value": None,
            "default": None,
        },
    ]
    assert api.asked == ["agentic.intent.classifier", "agentic.virtual.agents"]  # once each


def test_a_limit_is_named_by_its_namespace_and_key():
    with pytest.raises(ValueError, match="<namespace>/<key>"):
        _run(run_get_limits(_FakeLimitsApi(), names=["session.turn.requests.per.minute"]))


def test_a_limits_namespace_is_dotted_words_before_it_reaches_a_path():
    api = LiveObservabilityApi(client=None)
    with pytest.raises(ValueError, match="not a limits namespace"):
        _run(api.limits("../organizations"))


def test_wiring_get_limits_over_transport():
    seen = []

    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        seen.append(path)
        if path.startswith("/api/v2/organizations/limits/namespaces/architect"):
            limit = {"agenticvirtualagent.invocations.per.bot.flow.max": 50.0}
            return httpx.Response(200, json=_entities(limit))
        return httpx.Response(404, json={"message": f"unexpected {path}"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    name = "architect/agenticvirtualagent.invocations.per.bot.flow.max"
    out = _run(_run_get_limits(cfg, http, names=[name]))
    assert (out["limits"][0]["value"], out["limits"][0]["default"]) == (50.0, 50.0)
    assert seen == [
        "/api/v2/organizations/limits/namespaces/architect",
        "/api/v2/organizations/limits/namespaces/architect/defaults",
    ]


@dataclass
class _FakePeakApi:
    """The AVA aggregates by day and by minute: `days`, and `minutes` for each day, give each
    bucket's turns per media type, the groups Genesys answers with unasked."""

    days: dict = field(default_factory=dict)
    minutes: dict = field(default_factory=dict)  # by day: what that day's PT1M query answers
    bodies: list = field(default_factory=list)

    async def ava_aggregates(self, body: dict) -> dict:
        self.bodies.append(body)
        daily = body["granularity"] == "P1D"
        buckets = self.days if daily else self.minutes.get(body["interval"], {})
        return {
            "results": [
                {
                    "group": {"mediaType": media},
                    "data": [
                        {
                            "interval": interval,
                            "metrics": [
                                {"metric": "nAgenticVirtualAgentTurns", "stats": {"count": n}}
                            ],
                        }
                        for interval, n in counts.items()
                    ],
                }
                for media, counts in buckets.items()
            ]
        }


MON = "2026-11-10T20:00:00.000Z/2026-11-11T20:00:00.000Z"
TUE = "2026-11-11T20:00:00.000Z/2026-11-12T20:00:00.000Z"
AT_58 = "2026-11-11T22:58:00.000Z/2026-11-11T22:59:00.000Z"
AT_59 = "2026-11-11T22:59:00.000Z/2026-11-11T23:00:00.000Z"


MON_BURST = "2026-11-10T21:05:00.000Z/2026-11-10T21:06:00.000Z"


def test_the_busiest_minute_is_the_week_s_summed_over_media_types_on_any_day():
    # Tuesday has the most turns; Monday's short burst still has the busiest minute.
    api = _FakePeakApi(
        days={"Call": {MON: 300, TUE: 900}, "Message": {MON: 100, TUE: 200}},
        minutes={
            MON: {"Call": {MON_BURST: 150}, "Message": {MON_BURST: 30}},
            TUE: {"Call": {AT_58: 40, AT_59: 10}, "Message": {AT_58: 20, AT_59: 45}},
        },
    )
    out = _run(run_get_ava_turn_peak(api, now=lambda: NOW))
    assert out["interval"] == "2026-11-10T20:00:00.000Z/2026-11-17T20:00:00.000Z"
    assert out["busiestDay"] == {"interval": TUE, "turns": 1100}
    assert out["busiestMinute"] == {"interval": MON_BURST, "turns": 180}
    assert [(b["granularity"], b["interval"]) for b in api.bodies[1:]] == [
        ("PT1M", MON),
        ("PT1M", TUE),
    ]


def test_an_org_where_no_ava_took_a_turn_has_no_busiest_minute():
    api = _FakePeakApi()
    out = _run(run_get_ava_turn_peak(api, now=lambda: NOW))
    assert (out["busiestDay"], out["busiestMinute"]) == (None, None)
    assert len(api.bodies) == 1  # no day to look into


def test_the_org_wide_reads_are_registered():
    from testing_harness.org import dispatch

    assert {
        "get_limits",
        "get_ava_turn_peak",
        "get_execution_settings",
        "get_flow_execution",
    } <= set(dispatch.TOOLS)


def test_the_live_seam_posts_to_the_ava_aggregates_alone():
    from testing_harness.org.genesys.observability import READ_ONLY_POSTS

    assert READ_ONLY_POSTS == {AVA_AGGREGATES}


def test_wiring_get_execution_settings_over_transport():
    flow = "03737821-d123-4eaf-b52c-e769b296e54c"
    seen = []

    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        seen.append((request.method, path))
        if path == "/api/v2/flows/instances/settings/executiondata":
            return httpx.Response(200, json={"enabled": True})
        if path == "/api/v2/flows/instances/settings/loglevels/default":
            return httpx.Response(200, json={"logLevelCharacteristics": {"level": "Base"}})
        return httpx.Response(404, json={"message": "no level of its own"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(_run_get_execution_settings(cfg, http, flow_ids=[flow]))
    assert out == {"enabled": True, "defaultLevel": "Base", "flows": {flow: None}}
    assert seen == [
        ("GET", "/api/v2/flows/instances/settings/executiondata"),
        ("GET", "/api/v2/flows/instances/settings/loglevels/default"),
        ("GET", f"/api/v2/flows/{flow}/instances/settings/loglevels"),
    ]


def test_a_limits_namespace_with_a_trailing_newline_is_refused():
    with pytest.raises(ValueError, match="not a limits namespace"):
        _run(LiveObservabilityApi(client=None).limits("agentic.virtual.agents\n"))


def test_wiring_get_ava_turn_peak_over_transport():
    bodies = []
    day = "2026-11-11T20:00:00.000Z/2026-11-12T20:00:00.000Z"
    minute = "2026-11-11T22:58:00.000Z/2026-11-11T22:59:00.000Z"

    def handler(request):
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if request.method == "POST" and path == AVA_AGGREGATES:
            body = json.loads(request.content)
            bodies.append(body)
            bucket, count = (day, 7) if body["granularity"] == "P1D" else (minute, 3)
            metric = {"metric": "nAgenticVirtualAgentTurns", "stats": {"count": count}}
            data = [{"interval": bucket, "metrics": [metric]}]
            return httpx.Response(200, json={"results": [{"group": {}, "data": data}]})
        return httpx.Response(404, json={"message": f"unexpected {request.method} {path}"})

    cfg = load_config(env={"GENESYS_CLIENT_ID": "c", "GENESYS_CLIENT_SECRET": "s"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = _run(_run_get_ava_turn_peak(cfg, http))
    assert (out["busiestDay"]["turns"], out["busiestMinute"]["turns"]) == (7, 3)
    assert [body["granularity"] for body in bodies] == ["P1D", "PT1M"]
    assert bodies[1]["interval"] == day
