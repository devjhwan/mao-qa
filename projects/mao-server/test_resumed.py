"""Recording that a stopped session was told to continue (job 27, issue #20): POST /jobs/{id}/resumed and the MCP
tool record_resume, counted in job_results as automatic.resumed.
"""

import pytest


def resumed(http, job_id, body=None):
    return http.post(f"/jobs/{job_id}/resumed", **({} if body is None else {"json": body}))


def mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


@pytest.mark.parametrize("job_id", [999_999, 0, -1, 2**63, 10**30])
def test_unknown_jobs_are_404(client, job_id):
    r = resumed(client, job_id)
    assert r.status_code == 404, r.text
    assert mcp(client, "record_resume", {"job_id": job_id}).get("isError")


def test_the_tool_is_listed_with_job_id_and_an_optional_reason(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200, r.text
    tool = next(t for t in r.json()["result"]["tools"] if t["name"] == "record_resume")
    schema = tool["inputSchema"]
    assert "job_id" in schema["properties"] and "reason" in schema["properties"]
    assert schema.get("required") == ["job_id"]
