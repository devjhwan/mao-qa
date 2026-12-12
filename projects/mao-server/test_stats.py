"""Statistics per day, week or month (job 21, issue #15): GET /stats and the MCP tool get_stats.

Checked over HTTP against the server's real clock: the bucket layout in Europe/Madrid, jobs registered now landing in
the current bucket, the project filter, totals, errors, scopes, and that the change left job_results and the other
tools as they were. Sessions never start here, so usage, staging minutes and releases stay zero.
"""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from lib.client import send_concurrently
from lib.data import unique

MADRID = ZoneInfo("Europe/Madrid")
COUNT = {"day": 30, "week": 12, "month": 12}
USAGE = {"input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens", "cost_usd"}
UNITS = ("day", "week", "month")


def new_project(client) -> str:
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    return project


@pytest.fixture
def lab(client):
    return new_project(client)


def register(client, project, n=1):
    for _ in range(n):
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text


def stats(client, unit, project=None):
    params = {"unit": unit} | ({"project_id": project} if project is not None else {})
    r = client.get("/stats", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def expected_starts(unit, today):
    if unit == "day":
        return [today - timedelta(days=n) for n in range(29, -1, -1)]
    if unit == "week":
        monday = today - timedelta(days=today.weekday())
        return [monday - timedelta(weeks=n) for n in range(11, -1, -1)]
    months = today.year * 12 + today.month - 1
    return [date(m // 12, m % 12 + 1, 1) for m in range(months - 11, months + 1)]


def madrid_today():
    return datetime.now(MADRID).date()


def numbers(part):
    """Every number of a bucket or of totals, by path."""
    out = {f"jobs.{k}": v for k, v in part["jobs"].items()}
    out |= {f"minutes.{k}": v for k, v in part["minutes"].items()}
    out |= {f"usage.{kind}.{k}": v for kind, u in part["usage"].items() for k, v in u.items()}
    return out


def code(r):
    assert r.status_code < 500, r.text
    try:
        return r.status_code, r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return r.status_code, None


def mcp(client, name, arguments):
    """The tool's answer: its JSON result, or {"isError": True, "text": ...}."""
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return {"isError": True, "text": text} if result.get("isError") else json.loads(text)


# --- layout ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("unit", UNITS)
def test_buckets_are_the_recent_madrid_periods_oldest_first_ending_now(client, lab, unit):
    before = madrid_today()
    result = stats(client, unit, lab)
    after = madrid_today()
    starts = [date.fromisoformat(b["start"]) for b in result["buckets"]]
    assert starts in (expected_starts(unit, before), expected_starts(unit, after)), starts
    assert len(starts) == COUNT[unit] and starts == sorted(starts) and len(set(starts)) == len(starts)
    assert (result["unit"], result["project_id"], result["timezone"]) == (unit, lab, "Europe/Madrid")


@pytest.mark.parametrize("unit", UNITS)
def test_a_project_without_jobs_has_every_bucket_with_zeros(client, lab, unit):
    result = stats(client, unit, lab)
    for part in (*result["buckets"], result["totals"]):
        assert set(part) >= {"jobs", "minutes", "usage"}
        assert set(part["jobs"]) == {"registered", "released"}
        assert set(part["minutes"]) == {"waiting", "working", "attacking", "total"}
        assert set(part["usage"]) == {"implement", "qa"}
        assert all(set(u) == USAGE for u in part["usage"].values())
        assert set(numbers(part).values()) == {0}, part


# --- attribution and filter ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("unit", UNITS)
def test_jobs_registered_now_are_in_the_current_bucket_of_their_project_only(client, unit):
    mine, other = new_project(client), new_project(client)
    register(client, mine, 3)
    register(client, other, 2)
    result = stats(client, unit, mine)
    assert [b["jobs"]["registered"] for b in result["buckets"]] == [0] * (COUNT[unit] - 1) + [3]
    assert result["totals"]["jobs"] == {"registered": 3, "released": 0}
    assert stats(client, unit, other)["totals"]["jobs"]["registered"] == 2
    everything = stats(client, unit)
    assert everything["project_id"] is None
    assert everything["totals"]["jobs"]["registered"] >= 5


@pytest.mark.parametrize("unit", UNITS)
def test_totals_are_the_sum_of_the_buckets_for_all_projects(client, lab, unit):
    register(client, lab, 2)
    result = stats(client, unit)
    sums = {}
    for b in result["buckets"]:
        for path, value in numbers(b).items():
            sums[path] = sums.get(path, 0) + value
    totals = numbers(result["totals"])
    assert set(sums) == set(totals)
    assert all(abs(sums[p] - totals[p]) < 1e-6 for p in totals), (sums, totals)


def test_counts_stay_right_while_jobs_are_registered_at_the_same_time(client, server, project, lab):
    job = {"project_id": lab, "title": "T", "request": "R", "criteria": ["c"]}
    answers = send_concurrently(server, [("POST", "/jobs", {"json": job})] * 6 + [("GET", f"/stats?unit=day&project_id={lab}")] * 6,
                                headers=dict(project.auth_headers))
    assert [r.status_code for r in answers] == [201] * 6 + [200] * 6
    assert all(0 <= r.json()["totals"]["jobs"]["registered"] <= 6 for r in answers[6:])
    assert stats(client, "day", lab)["totals"]["jobs"]["registered"] == 6


def test_asking_for_stats_changes_nothing(client, lab):
    register(client, lab)
    jobs = client.get("/jobs", params={"project_id": lab}).json()
    results = client.get(f"/projects/{lab}/results").json()
    for unit in UNITS * 2:
        stats(client, unit, lab)
        stats(client, unit)
    assert client.get("/jobs", params={"project_id": lab}).json() == jobs
    assert client.get(f"/projects/{lab}/results").json() == results


# --- errors and security ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("query", [
    {}, {"unit": ""}, {"unit": "year"}, {"unit": "DAY"}, {"unit": " day"}, {"unit": "days"},
    {"project_id": "x"},
])
def test_a_missing_or_wrong_unit_is_400(client, lab, query):
    assert code(client.get("/stats", params={**query, **({"project_id": lab} if "unit" in query else {})})) \
        == (400, "INVALID_REQUEST")


@pytest.mark.parametrize("project", ["", "nope-" + "x" * 300, "' OR 1=1 --", "%", "_", "프로젝트 🚀", "../projects"])
def test_an_unknown_project_is_404_and_shows_nothing(client, lab, project):
    register(client, lab)
    r = client.get("/stats", params={"unit": "week", "project_id": project})
    assert code(r) == (404, "PROJECT_NOT_FOUND")
    assert "buckets" not in r.text


def test_a_wrong_unit_is_reported_before_or_instead_of_an_unknown_project(client):
    status, _ = code(client.get("/stats", params={"unit": "year", "project_id": "nope"}))
    assert status in (400, 404)


def test_without_a_token_nothing_is_shown(anonymous_client, client, lab):
    register(client, lab)
    for params in ({"unit": "day"}, {"unit": "day", "project_id": lab}, {"unit": "year"}):
        r = anonymous_client.get("/stats", params=params)
        assert r.status_code == 401 and "buckets" not in r.text
    bad = httpx.Client(base_url=str(client.base_url), headers={"Authorization": "Bearer wrong"}, trust_env=False)
    with bad:
        assert bad.get("/stats", params={"unit": "day"}).status_code == 401


def test_a_read_token_sees_stats_but_still_cannot_write(client, server, lab):
    r = client.post("/auth/tokens", json={"name": unique("reader"), "scope": "read"})
    assert r.status_code == 201, r.text
    with httpx.Client(base_url=server, headers={"Authorization": f"Bearer {r.json()['token']}"}, trust_env=False) as ro:
        assert ro.get("/stats", params={"unit": "month", "project_id": lab}).status_code == 200
        assert ro.get("/stats", params={"unit": "month"}).status_code == 200
        job = {"project_id": lab, "title": "T", "request": "R", "criteria": ["c"]}
        assert code(ro.post("/jobs", json=job)) == (403, "FORBIDDEN")
    assert stats(client, "day", lab)["totals"]["jobs"]["registered"] == 0


# --- MCP and the rest ------------------------------------------------------------------------------------------------

def test_get_stats_is_a_read_only_tool_and_the_old_tools_remain(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert {"list_projects", "register_job", "search_jobs", "get_job", "job_results", "record_usage",
            "create_issue", "get_issue", "get_stats"} <= set(tools)
    stats_tool = tools["get_stats"]
    assert stats_tool["annotations"]["readOnlyHint"] is True
    assert stats_tool["inputSchema"]["required"] == ["unit"]
    assert set(stats_tool["inputSchema"]["properties"]) == {"unit", "project_id"}
    assert tools["job_results"]["annotations"]["readOnlyHint"] is True


@pytest.mark.parametrize("unit", UNITS)
def test_get_stats_answers_like_the_endpoint(client, lab, unit):
    register(client, lab, 2)
    assert mcp(client, "get_stats", {"unit": unit, "project_id": lab}) == stats(client, unit, lab)
    everything = mcp(client, "get_stats", {"unit": unit})
    assert everything["project_id"] is None and len(everything["buckets"]) == COUNT[unit]


@pytest.mark.parametrize("arguments, says", [
    ({"unit": "year"}, "unit"), ({}, "unit"), ({"unit": None}, "unit"),
    ({"unit": "day", "project_id": "nope"}, "project nope not found"),
    ({"unit": "day", "other": 1}, "other"),
])
def test_get_stats_explains_mistakes(client, arguments, says):
    answer = mcp(client, "get_stats", arguments)
    assert answer.get("isError") is True and says in answer["text"], answer


def test_job_results_still_measure_a_job_that_has_not_started(client, lab):
    """The minutes of job_results were moved into a function the statistics share; their values must not change."""
    register(client, lab)
    row, = client.get(f"/projects/{lab}/results").json()
    assert row["minutes"] == {"waiting": None, "working": None, "attacking": None, "total": None}
    assert row["state"] == "queued"
    assert row["usage"]["implement"]["sessions"] == 0 and "unmeasured" in row["usage"]["implement"]
    assert mcp(client, "job_results", {"project_id": lab}) == [row]
