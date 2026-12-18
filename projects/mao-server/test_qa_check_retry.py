"""A person re-runs a qa.yml check that ended in an error (job 19, issue #13): retry_qa_check,
POST /jobs/{id}/qa-check/retry.
"""

import pytest


def retry(client, job_id, body=None):
    return client.post(f"/jobs/{job_id}/qa-check/retry", **({} if body is None else {"json": body}))


def mcp(client, name, arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


@pytest.mark.parametrize("job_id", [999_999_999, 0, -1, 2**63, 2**64, -(2**63) - 1])
def test_a_missing_or_impossible_job_is_404(client, job_id):
    r = retry(client, job_id)
    assert r.status_code == 404, r.text
    out = mcp(client, "retry_qa_check", {"job_id": job_id})
    assert out.get("isError") and "not found" in out["content"][0]["text"].lower(), out
