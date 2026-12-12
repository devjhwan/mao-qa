"""Demo mode (BOOKING_DEMO=1): reset, daily reset, caps, the 40-character limit and the demo data, over HTTP.

The main instance runs without demo mode; `demo_client` talks to a second instance with BOOKING_DEMO=1."""

import time

import pytest

from lib.client import send_concurrently

DEMO_RESOURCES = {"room-a": "Room A", "room-b": "Room B", "focus-booth": "Focus Booth", "board-room": "Board Room"}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri")
# Demo mode checks every 30 seconds whether the daily reset time has come.
DAILY_CHECK_SECONDS = 30
TOO_LONG = "input strings must be at most 40 characters"


def state(http) -> dict:
    """Everything a visitor or the admin can see, without generated ids."""
    bookings = http.get("/bookings", params={"size": 100}).json()["contents"]
    resources = http.get("/resources", params={"size": 100}).json()["contents"]
    return {
        "settings": http.get("/settings").json(),
        "resources": resources,
        "holidays": http.get("/holidays", params={"size": 100}).json()["contents"],
        "closures": {r["id"]: [{k: v for k, v in c.items() if k != "id"} for c in
                               http.get(f"/resources/{r['id']}/closures").json()] for r in resources},
        "bookings": [{k: v for k, v in b.items() if k != "id"} for b in bookings],
    }


def booking(resource_id: str, start: str, end: str) -> dict:
    return {"resource_id": resource_id, "start": start, "end": end}


# Without demo mode

def test_without_demo_mode_reset_is_404_and_no_demo_limits_apply(client, anonymous_client):
    assert client.post("/test/reset").status_code == 200
    try:
        assert anonymous_client.post("/demo/reset").status_code == 404
        assert client.post("/demo/reset").status_code == 404
        assert client.get("/resources").json()["total_length"] == 0
        assert client.post("/resources", json={"id": "r" * 41, "name": "n" * 41}).status_code == 201
        assert client.get("/resources", params={"x" * 41: "y" * 41}).status_code == 200
        assert client.get("/me/bookings", headers={"X-User-Id": "u" * 41}).status_code == 200
        replies = send_concurrently(str(client.base_url), [
            ("POST", "/resources", {"json": {"id": f"many-{i}", "name": "m"}}) for i in range(51)
        ], headers=dict(client.headers))
        assert [r.status_code for r in replies] == [201] * 51
    finally:
        client.post("/test/reset")


# The demo data

def test_initial_data_is_relative_to_the_reset_day(demo_client, demo_anonymous):
    settings = demo_anonymous.get("/settings").json()
    assert settings["timezone"] == "America/Chicago"
    assert all(settings["weekly"][day] == [["08:00", "18:00"]] for day in WEEKDAYS)
    assert settings["weekly"]["sat"] == settings["weekly"]["sun"] == []
    assert settings["open_on_holidays"] is False

    resources = demo_anonymous.get("/resources").json()["contents"]
    assert {r["id"]: r["name"] for r in resources} == DEMO_RESOURCES
    holidays = {h["date"]: h["name"] for h in demo_anonymous.get("/holidays", params={"size": 100}).json()["contents"]}
    assert {"2026-11-26", "2026-12-25", "2027-01-01", "2027-07-05"} <= set(holidays)

    closures = {r: demo_anonymous.get(f"/resources/{r}/closures").json() for r in DEMO_RESOURCES}
    assert [len(c) for r, c in closures.items() if r != "board-room"] == [0, 0, 0]
    assert len(closures["board-room"]) == 1

    # The clock is Monday 2026-12-07 09:00: the bookings are on the following open days.
    bookings = demo_client.get("/bookings").json()["contents"]
    assert bookings and {b["user_id"] for b in bookings} == {"demo-carol"}
    assert all(b["start"] > "2026-12-07T09:00" and b["start"][:10] <= "2026-12-14" for b in bookings)
    taken = bookings[0]
    free = demo_anonymous.get(f"/resources/{taken['resource_id']}/availability",
                              params={"date": taken["start"][:10]}).json()["free"]
    assert not any(s <= taken["start"][11:] < e for s, e in free)
    conflict = demo_client.post("/bookings", json=booking(taken["resource_id"], taken["start"], taken["end"]))
    assert conflict.status_code == 409


def test_bookings_follow_the_reset_day_across_holidays(demo_client):
    # Wednesday 2026-12-23: Thursday the 24th is open, Friday the 25th is Christmas, then the weekend.
    demo_client.put("/test/clock", json={"now": "2026-12-23T09:00"})
    assert demo_client.post("/demo/reset").status_code == 200
    days = sorted({b["start"][:10] for b in demo_client.get("/bookings").json()["contents"]})
    assert days == ["2026-12-24", "2026-12-28"]


def test_board_room_override_differs_from_the_shared_settings_in_a_holiday_week(demo_client, demo_anonymous):
    """The Board Room override is there to show that a resource can differ from the shared settings. Reset in
    the week of Christmas 2026 (a Friday), it falls on the holiday, when every room is closed anyway, so Board Room
    looks exactly like the others."""
    demo_client.put("/test/clock", json={"now": "2026-12-21T09:00"})
    assert demo_client.post("/demo/reset").status_code == 200
    [closure] = demo_anonymous.get("/resources/board-room/closures").json()
    day = closure["start"][:10]
    board_room = demo_anonymous.get("/resources/board-room/availability", params={"date": day}).json()["free"]
    room_a = demo_anonymous.get("/resources/room-a/availability", params={"date": day}).json()["free"]
    assert board_room != room_a, f"the Board Room override on {day} changes nothing: the facility is closed that day"


# Reset

def test_reset_needs_no_token_and_restores_everything(demo_client, demo_anonymous):
    initial = state(demo_client)
    demo_client.put("/settings", json={**initial["settings"], "timezone": "Asia/Tokyo"})
    demo_client.delete("/resources/room-b")
    demo_client.patch("/resources/room-a", json={"name": "Renamed"})
    demo_client.post("/resources", json={"id": "extra", "name": "Extra"})
    demo_client.post("/holidays", json={"date": "2026-12-08", "name": "Made up"})
    demo_client.delete("/holidays/2026-12-25")
    demo_client.post("/resources/room-a/closures", json={"start": "2026-12-09T08:00", "end": "2026-12-09T18:00"})
    demo_client.post("/bookings", json=booking("focus-booth", "2026-12-10T08:00", "2026-12-10T09:00"))
    assert state(demo_client) != initial

    reply = demo_anonymous.post("/demo/reset")
    assert (reply.status_code, reply.json()) == (200, {})
    assert state(demo_client) == initial


def test_concurrent_resets_leave_exactly_the_demo_data(demo_client, demo_project):
    initial = state(demo_client)
    requests = [("POST", "/demo/reset")] * 20
    replies = send_concurrently(demo_project.base_url, requests)
    assert {r.status_code for r in replies} == {200}
    assert state(demo_client) == initial


def test_demo_mode_keeps_admin_endpoints_behind_the_token(demo_anonymous):
    assert demo_anonymous.post("/resources", json={"id": "x", "name": "x"}).status_code == 401
    assert demo_anonymous.get("/bookings").status_code == 401
    assert demo_anonymous.get("/logs").status_code == 401
    assert demo_anonymous.put("/test/clock", json={"now": "2026-12-07T09:00"}).status_code == 401
    assert demo_anonymous.delete("/resources/room-a").status_code == 401
    assert demo_anonymous.get("/demo/reset").status_code == 405


# The 40-character limit

@pytest.mark.parametrize("request_kwargs", [
    {"method": "POST", "url": "/resources", "json": {"id": "x" * 41, "name": "n"}},
    {"method": "POST", "url": "/resources", "json": {"id": "x", "name": "n" * 41}},
    {"method": "POST", "url": "/resources", "json": {"id": "x", "name": "n", "k" * 41: 1}},
    {"method": "POST", "url": "/bookings",
     "json": {**booking("room-a", "2026-12-08T15:00", "2026-12-08T16:00"), "note": ["n" * 41]}},
    {"method": "PATCH", "url": "/resources/room-a", "json": {"name": "n" * 41}},
    {"method": "POST", "url": "/holidays", "json": {"date": "2026-12-10", "name": "h" * 41}},
    {"method": "GET", "url": "/resources", "params": {"page": "1" * 41}},
    {"method": "GET", "url": "/resources", "params": {"k" * 41: "1"}},
    {"method": "POST", "url": "/bookings", "headers": {"X-User-Id": "u" * 41},
     "json": booking("room-a", "2026-12-08T15:00", "2026-12-08T16:00")},
])
def test_a_41_character_input_is_400_and_changes_nothing(demo_client, request_kwargs):
    before = state(demo_client)
    reply = demo_client.request(**request_kwargs)
    assert (reply.status_code, reply.json()) == (400, {"detail": TOO_LONG})
    assert state(demo_client) == before


def test_40_characters_are_accepted(demo_client):
    name = "n" * 40
    assert demo_client.post("/resources", json={"id": "r" * 40, "name": name}).status_code == 201
    reply = demo_client.post("/bookings", headers={"X-User-Id": "u" * 40},
                             json=booking("r" * 40, "2026-12-08T15:00", "2026-12-08T16:00"))
    assert reply.status_code == 201
    assert demo_client.get("/me/bookings", headers={"X-User-Id": "u" * 40}).json()[0]["resource_name"] == name


# Caps

def test_resource_cap_is_50(demo_client, demo_project):
    replies = send_concurrently(demo_project.base_url, [
        ("POST", "/resources", {"json": {"id": f"cap-{i}", "name": "c"}}) for i in range(50)
    ], headers=dict(demo_client.headers))
    assert sorted(r.status_code for r in replies) == [201] * 46 + [409] * 4
    assert demo_client.get("/resources").json()["total_length"] == 50
    refused = demo_client.post("/resources", json={"id": "one-more", "name": "c"})
    assert refused.status_code == 409 and "50" in refused.json()["detail"]
    demo_client.delete("/resources/cap-0")
    assert demo_client.post("/resources", json={"id": "one-more", "name": "c"}).status_code == 201


def test_booking_cap_is_2000_even_at_the_same_time(demo_client, demo_project):
    send_concurrently(demo_project.base_url, [
        ("POST", "/resources", {"json": {"id": f"cap-{i}", "name": "c"}}) for i in range(46)
    ], headers=dict(demo_client.headers))
    resources = [r["id"] for r in demo_client.get("/resources", params={"size": 100}).json()["contents"]]
    assert len(resources) == 50
    # 50 resources x 40 quarter hours of Wednesday 2027-02-03 = 2000 slots; 4 demo bookings already exist.
    slots = [(r, f"2027-02-03T{8 + q // 4:02d}:{q % 4 * 15:02d}", f"2027-02-03T{8 + (q + 1) // 4:02d}:{(q + 1) % 4 * 15:02d}")
             for r in resources for q in range(40)]
    headers = dict(demo_client.headers)
    for i in range(0, len(slots), 200):
        replies = send_concurrently(demo_project.base_url, [
            ("POST", "/bookings", {"json": booking(*slot)}) for slot in slots[i:i + 200]
        ], headers=headers)
    total = demo_client.get("/bookings", params={"size": 1}).json()["total_length"]
    assert total == 2000
    assert replies[-1].status_code == 409 and "2000" in replies[-1].json()["detail"]
    some = demo_client.get("/bookings", params={"size": 1}).json()["contents"][0]
    assert demo_client.delete(f"/bookings/{some['id']}").status_code == 204
    assert demo_client.post("/bookings", json=booking(some["resource_id"], some["start"], some["end"])).status_code == 201
    assert demo_client.post("/bookings", json=booking("room-a", "2027-02-04T08:00", "2027-02-04T09:00")).status_code == 409


def test_log_keeps_the_newest_20000_entries(demo_client, demo_project):
    headers = dict(demo_client.headers)
    for i in range(0, 20000, 500):
        send_concurrently(demo_project.base_url, [
            ("PATCH", "/resources/room-a", {"json": {"name": f"n{j}"}}) for j in range(i, i + 500)
        ], headers=headers)
    logs = demo_client.get("/logs", params={"size": 100}).json()
    assert logs["total_length"] == 20000
    assert demo_client.get("/logs", params={"type": "resource.added"}).json()["total_length"] == 0
    oldest = demo_client.get("/logs", params={"size": 100, "page": logs["total_pages"]}).json()["contents"][-1]
    assert (oldest["type"], oldest["before_name"]) == ("resource.renamed", "Room A")
    assert demo_client.post("/holidays", json={"date": "2026-12-10", "name": "h"}).status_code == 201
    logs = demo_client.get("/logs", params={"size": 1}).json()
    assert logs["total_length"] == 20000 and logs["contents"][0]["type"] == "holiday.added"
    assert demo_client.post("/demo/reset").status_code == 200
    assert demo_client.get("/logs", params={"type": "resource.renamed"}).json()["total_length"] == 0


# The daily reset. The demo_project fixture moved the clock past 2099-01-01 04:00, so the next one is due
# 2099-01-02 04:00 (America/Chicago, the demo timezone).

def test_daily_reset_runs_at_4_in_chicago_and_not_before(demo_client, wait_for_demo_reset):
    demo_client.put("/test/clock", json={"now": "2099-01-02T03:45"})
    assert demo_client.post("/resources", json={"id": "marker", "name": "m"}).status_code == 201
    time.sleep(DAILY_CHECK_SECONDS + 2)
    assert demo_client.get("/resources/marker/closures").status_code == 200, "reset before 04:00"

    demo_client.put("/test/clock", json={"now": "2099-01-02T04:00"})
    assert wait_for_demo_reset(demo_client, "2099-01-02T04:00"), "no reset at 04:00"
    assert demo_client.get("/resources/marker/closures").status_code == 404
    # Friday 2099-01-02: the bookings are on the next open days, Monday and Tuesday.
    days = sorted({b["start"][:10] for b in demo_client.get("/bookings").json()["contents"]})
    assert days == ["2099-01-05", "2099-01-06"]
