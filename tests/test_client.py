import threading
import time

from lib.client import auth_headers, client, send_concurrently
from lib.server import Project


def test_auth_headers_are_a_copy_of_the_project_headers():
    project = Project(id="p", repo="o/p", image="i", install="", run="", port=1, ready_path="/", openapi_path="/o",
                      auth_headers={"Authorization": "Bearer t"})
    headers = auth_headers(project)
    headers["X"] = "1"
    assert project.auth_headers == {"Authorization": "Bearer t"}


def test_client_sends_headers_to_the_base_url_without_proxy(fake_http, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    url, seen = fake_http(lambda *a: (200, {}))
    with client(url, {"Authorization": "Bearer t"}) as http:
        assert http.get("/x").status_code == 200
    assert seen[0][1] == "/x" and seen[0][2]["Authorization"] == "Bearer t"


def test_send_concurrently_overlaps_requests_and_keeps_order(fake_http):
    lock, active, peak = threading.Lock(), [0], [0]

    def answer(method, path, headers):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.3)
        with lock:
            active[0] -= 1
        return 200, {"path": path, "method": method}

    url, seen = fake_http(answer)
    requests = [("GET", f"/item/{i}") for i in range(5)] + [("POST", "/item", {"json": {"a": 1}})]
    responses = send_concurrently(url, requests, headers={"X-User-Id": "u"})
    assert [r.json() for r in responses] == [{"path": f"/item/{i}", "method": "GET"} for i in range(5)] + [
        {"path": "/item", "method": "POST"}]
    assert peak[0] == 6
    assert all(headers["X-User-Id"] == "u" for _, _, headers in seen)
