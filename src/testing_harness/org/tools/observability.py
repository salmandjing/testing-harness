"""The org-wide observability reads: a flow execution's history, whether Architect records
execution data, the org's limits, and the busiest minute of AVA turns (from the AVA aggregates,
the data behind the Agentic Virtual Agent Performance dashboard). The helpers the Monitor's
call reads share (tools/calls.py) live here too."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta

from testing_harness.org.genesys.client import GenesysApiError
from testing_harness.org.genesys.observability import ObservabilityApi

LOOKBACK = timedelta(days=7)  # how far back the busiest minute is looked for
POLL_SECONDS = 2.0
_ENDINGS = frozenset({"Exit", "Disconnect"})
_STAMP = "%Y-%m-%dT%H:%M:%S.000Z"


def _utc(stamp: str) -> datetime:
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _rows(response: dict) -> Iterator[tuple[dict, str, dict]]:
    """(group, metric, stats) for every metric of every group in an aggregates response."""
    for result in response.get("results") or []:
        group = result.get("group") or {}
        for data in result.get("data") or []:
            for metric in data.get("metrics") or []:
                yield group, metric.get("metric"), metric.get("stats") or {}


JOB_TIMEOUT_SECONDS = 30  # a job usually finishes on its first status read
_JOB_DONE = ("Success", "Failed")


async def run_get_flow_execution(
    api: ObservabilityApi,
    *,
    instance_id: str,
    wait_seconds: float = 0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict:
    """A flow execution's history, the data Architect's replay is built from: its job, waited
    for, and each of its files downloaded. Architect writes it once the flow has ended. Until
    then Genesys answers with a 404, or with a finished job whose only file failed with a 404;
    either is asked for again every POLL_SECONDS until wait_seconds pass, and found=false when it
    never landed. A file that failed otherwise is named in failedFiles."""
    deadline = monotonic() + wait_seconds
    while True:
        job = await _finished_job(api, instance_id, sleep=sleep, monotonic=monotonic)
        if job is not None and not _not_written(job):
            break
        if monotonic() >= deadline:
            return {"instanceId": instance_id, "found": False}
        await sleep(POLL_SECONDS)
    flows, failed = [], []
    if job.get("jobState") == "Success":
        for entity in job.get("entities") or []:
            if entity.get("failed") or not entity.get("downloadUri"):
                failed.append({"id": entity.get("id"), "statusCode": entity.get("statusCode")})
                continue
            flow = (await api.download(entity["downloadUri"])).get("flow") or {}
            flows.append(
                {
                    "flowType": flow.get("flowType"),
                    "flowVersion": flow.get("flowVersion"),
                    "logLevel": (flow.get("executionInfo") or {}).get("logLevel"),
                    "isTruncated": flow.get("isTruncated"),
                    "execution": flow.get("execution") or [],
                }
            )
    out = {
        "instanceId": instance_id,
        "found": True,
        "jobState": job.get("jobState"),
        "flows": flows,
    }
    return {**out, "failedFiles": failed} if failed else out


async def _finished_job(
    api: ObservabilityApi,
    instance_id: str,
    *,
    sleep: Callable[[float], Awaitable[None]],
    monotonic: Callable[[], float],
) -> dict | None:
    """The instance's job, waited for up to JOB_TIMEOUT_SECONDS; None while Genesys has no such
    instance (a 404)."""
    try:
        job = await api.start_execution_job(instance_id)
    except GenesysApiError as exc:
        if exc.status != 404:
            raise
        return None
    job_deadline = monotonic() + JOB_TIMEOUT_SECONDS
    while job.get("jobState") not in _JOB_DONE and monotonic() < job_deadline:
        await sleep(POLL_SECONDS)
        job = await api.execution_job(job["id"])
    return job


def _not_written(job: dict) -> bool:
    """A finished job that found no file for the execution: none, or each one a 404 (Genesys
    sends the status as text, "404")."""
    if job.get("jobState") != "Success":
        return False
    entities = job.get("entities") or []
    return all(e.get("failed") and str(e.get("statusCode")) == "404" for e in entities)


async def run_get_execution_settings(
    api: ObservabilityApi, *, flow_ids: list[str] | tuple[str, ...] = ()
) -> dict:
    """Whether Architect records execution data in this org, its default log level, and each
    named flow's own level (None when it has none, so the default applies)."""
    enabled = (await api.execution_data_setting()).get("enabled")
    default = ((await api.default_log_level()).get("logLevelCharacteristics") or {}).get("level")
    flows: dict[str, str | None] = {}
    for flow_id in flow_ids:
        try:
            own = await api.flow_log_level(flow_id)
        except GenesysApiError as exc:
            if exc.status != 404:
                raise
            own = {}
        flows[flow_id] = (own.get("logLevelCharacteristics") or {}).get("level")
    return {"enabled": bool(enabled), "defaultLevel": default, "flows": flows}


async def run_get_limits(api: ObservabilityApi, *, names: list[str] | tuple[str, ...]) -> dict:
    """Each limit named "<namespace>/<key>", as the org has it and as Genesys ships it: {limits:
    [{namespace, key, value, default}]}, value and default None for a key the namespace does not
    list. Each namespace is read once."""
    wanted = [_limit_name(name) for name in names]
    org: dict[str, dict] = {}
    shipped: dict[str, dict] = {}
    for namespace in sorted({namespace for namespace, _ in wanted}):
        org[namespace] = _by_key(await api.limits(namespace))
        shipped[namespace] = _by_key(await api.limit_defaults(namespace))
    return {
        "limits": [
            {
                "namespace": namespace,
                "key": key,
                "value": org[namespace].get(key),
                "default": shipped[namespace].get(key),
            }
            for namespace, key in wanted
        ]
    }


def _limit_name(name: str) -> tuple[str, str]:
    namespace, _, key = str(name).partition("/")
    if not namespace or not key:
        raise ValueError(f"a limit is named <namespace>/<key>, not {name!r}")
    return namespace, key


def _by_key(response: dict) -> dict:
    return {entry.get("key"): entry.get("value") for entry in response.get("entities") or []}


_TURN_METRIC = "nAgenticVirtualAgentTurns"


async def run_get_ava_turn_peak(
    api: ObservabilityApi, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> dict:
    """The org's busiest minute of AVA turns in the last LOOKBACK, from the AVA aggregates,
    preview and live turns together: each day's turns, then each day that had any by the minute,
    so a short burst on a quiet day counts; each bucket summed over the media types Genesys
    groups by. {interval, busiestDay, busiestMinute}, each {interval, turns}, or None when no AVA
    took a turn."""
    end = now().astimezone(UTC).replace(second=0, microsecond=0)
    interval = f"{(end - LOOKBACK).strftime(_STAMP)}/{end.strftime(_STAMP)}"
    days = _turns_by_bucket(await api.ava_aggregates(_peak_body(interval, "P1D")))
    minutes: dict[str, int] = {}
    for day in sorted(day for day, turns in days.items() if turns):
        minutes |= _turns_by_bucket(await api.ava_aggregates(_peak_body(day, "PT1M")))
    return {"interval": interval, "busiestDay": _busiest(days), "busiestMinute": _busiest(minutes)}


def _peak_body(interval: str, granularity: str) -> dict:
    return {"interval": interval, "granularity": granularity, "metrics": [_TURN_METRIC]}


def _turns_by_bucket(response: dict) -> dict[str, int]:
    """Each bucket's AVA turns, summed over the groups Genesys answers with."""
    out: dict[str, int] = {}
    for result in response.get("results") or []:
        for data in result.get("data") or []:
            for metric in data.get("metrics") or []:
                if metric.get("metric") == _TURN_METRIC:
                    count = int((metric.get("stats") or {}).get("count", 0))
                    out[data.get("interval")] = out.get(data.get("interval"), 0) + count
    return out


def _busiest(buckets: dict[str, int]) -> dict | None:
    if not any(buckets.values()):
        return None
    bucket = max(buckets, key=buckets.__getitem__)
    return {"interval": bucket, "turns": buckets[bucket]}
