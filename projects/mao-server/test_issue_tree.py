"""Issues form a tree (job 20, issue #19): parent_id, depth 8, no cycles, no open issue under a closed one.

Checked over HTTP and the MCP endpoint, together with the rules issues had before (linked jobs, projects).
"""

import json

import pytest

from lib.client import send_concurrently
from lib.data import unique


@pytest.fixture
def lab(client):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    return project


def make(client, project, parent=None, **extra):
    body = {"project_ids": [project], "title": "I", "body": "B", **extra}
    if parent is not None:
        body["parent_id"] = parent
    r = client.post("/issues", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def chain(client, project, n):
    """n issues, each the child of the one before; the first is top-level."""
    ids = [make(client, project)]
    for _ in range(n - 1):
        ids.append(make(client, project, ids[-1]))
    return ids


def code(r):
    assert r.status_code != 500, r.text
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


def parent_of(client, issue):
    return client.get(f"/issues/{issue}").json()["parent_id"]


# --- structure and moves -------------------------------------------------------------------------------------------

def test_moving_a_subtree_keeps_its_shape_and_updates_both_parents(client, lab):
    a, b = make(client, lab), make(client, lab)
    x = make(client, lab, a)
    y = make(client, lab, x)
    r = client.patch(f"/issues/{x}", json={"parent_id": b})
    assert r.status_code == 200 and r.json()["parent_id"] == b
    assert client.get(f"/issues/{a}").json()["children"] == []
    assert [c["id"] for c in client.get(f"/issues/{b}").json()["children"]] == [x]
    assert parent_of(client, y) == x, "the grandchild stays under its own parent"


def test_moving_under_a_sibling_or_a_cousin_is_not_a_cycle(client, lab):
    root = make(client, lab)
    a, b = make(client, lab, root), make(client, lab, root)
    b1 = make(client, lab, b)
    assert client.patch(f"/issues/{a}", json={"parent_id": b1}).status_code == 200
    assert client.patch(f"/issues/{b}", json={"parent_id": a}).status_code != 200, "b1 under b, a under b1: a cycle"
    assert parent_of(client, b) == root


def test_a_refused_patch_changes_nothing_else_in_it(client, lab):
    a = make(client, lab)
    b = make(client, lab, a)
    r = client.patch(f"/issues/{a}", json={"title": "New title", "parent_id": b})
    assert code(r) == (400, "ISSUE_CYCLE")
    issue = client.get(f"/issues/{a}").json()
    assert issue["title"] == "I" and issue["parent_id"] is None


def test_depth_counts_the_deepest_branch_of_the_moved_subtree(client, lab):
    top = chain(client, lab, 4)                 # levels 1..4
    x = make(client, lab)                       # x with a shallow and a deep branch: height 5
    make(client, lab, x)
    tail = x
    for _ in range(4):
        tail = make(client, lab, tail)
    assert code(client.patch(f"/issues/{x}", json={"parent_id": top[3]})) == (400, "ISSUE_TOO_DEEP")  # 4 + 5 = 9
    assert parent_of(client, x) is None
    assert client.patch(f"/issues/{x}", json={"parent_id": top[2]}).status_code == 200                 # 3 + 5 = 8


def test_a_full_depth_tree_moved_up_frees_room_below(client, lab):
    ids = chain(client, lab, 8)
    assert code(client.post("/issues", json={"project_ids": [lab], "title": "I", "body": "B",
                                             "parent_id": ids[-1]})) == (400, "ISSUE_TOO_DEEP")
    assert client.patch(f"/issues/{ids[4]}", json={"parent_id": None}).status_code == 200
    assert make(client, lab, ids[-1])            # ids[-1] is now level 4


def test_unknown_parent_on_patch_is_not_found(client, lab):
    a = make(client, lab)
    for missing in (999_999_999, 0, -1, 2**63, 2**64):
        assert code(client.patch(f"/issues/{a}", json={"parent_id": missing})) == (404, "ISSUE_NOT_FOUND"), missing
    assert parent_of(client, a) is None


@pytest.mark.parametrize("value", ["x", [1], {"id": 1}, 1.5])
def test_a_parent_id_of_the_wrong_type_is_400(client, lab, value):
    a = make(client, lab)
    assert client.post("/issues", json={"project_ids": [lab], "title": "I", "body": "B", "parent_id": value}
                       ).status_code == 400
    assert client.patch(f"/issues/{a}", json={"parent_id": value}).status_code == 400
    assert parent_of(client, a) is None


def test_parent_and_child_of_different_projects(client, lab):
    other = unique("qa")
    assert client.post("/projects", json={"id": other, "name": "Q", "repo": f"me/{other}",
                                          "routine_id": "trig_1"}).status_code == 201
    a = make(client, lab)
    b = make(client, other, a)
    assert parent_of(client, b) == a
    listed = client.get("/issues", params={"project_id": other, "parent_id": a}).json()["contents"]
    assert [i["id"] for i in listed] == [b]


# --- opening and closing -------------------------------------------------------------------------------------------

def test_closing_bottom_up_then_reopening_top_down(client, lab):
    a, b, c = chain(client, lab, 3)
    for issue in (a, b):
        assert code(client.post(f"/issues/{issue}/close", json={"reason": "dropped"})) == (409, "ISSUE_HAS_OPEN_CHILD")
    for issue in (c, b, a):
        assert client.post(f"/issues/{issue}/close", json={"reason": "done"}).status_code == 200
    for issue in (c, b):
        assert code(client.post(f"/issues/{issue}/reopen")) == (409, "ISSUE_PARENT_CLOSED")
    for issue in (a, b, c):
        assert client.post(f"/issues/{issue}/reopen").status_code == 200


def test_a_closed_child_does_not_block_closing_its_parent(client, lab):
    a = make(client, lab)
    b, c = make(client, lab, a), make(client, lab, a)
    client.post(f"/issues/{b}/close", json={"reason": "done"})
    assert code(client.post(f"/issues/{a}/close", json={"reason": "done"})) == (409, "ISSUE_HAS_OPEN_CHILD")
    client.post(f"/issues/{c}/close", json={"reason": "dropped"})
    assert client.post(f"/issues/{a}/close", json={"reason": "done"}).status_code == 200


def test_a_closed_issue_may_move_under_a_closed_parent_but_an_open_one_may_not(client, lab):
    p, x, y = make(client, lab), make(client, lab), make(client, lab)
    client.post(f"/issues/{p}/close", json={"reason": "done"})
    client.post(f"/issues/{x}/close", json={"reason": "done"})
    assert client.patch(f"/issues/{x}", json={"parent_id": p}).status_code == 200
    assert code(client.patch(f"/issues/{y}", json={"parent_id": p})) == (409, "ISSUE_PARENT_CLOSED")
    assert parent_of(client, y) is None


def test_detaching_lets_an_issue_under_a_closed_parent_reopen(client, lab):
    p = make(client, lab)
    x = make(client, lab, p)
    client.post(f"/issues/{x}/close", json={"reason": "done"})
    client.post(f"/issues/{p}/close", json={"reason": "done"})
    assert client.patch(f"/issues/{x}", json={"parent_id": None}).status_code == 200
    assert client.post(f"/issues/{x}/reopen").status_code == 200


def test_an_active_job_still_blocks_closing_and_children_do_not_hide_it(client, lab):
    a = make(client, lab)
    job = client.post("/jobs", json={"project_id": lab, "title": "T", "request": "R", "criteria": ["c"], "issue_id": a})
    assert job.status_code == 201, job.text
    assert code(client.post(f"/issues/{a}/close", json={"reason": "done"})) == (409, "ISSUE_HAS_ACTIVE_JOB")
    b = make(client, lab, a)
    assert client.post(f"/issues/{b}/close", json={"reason": "done"}).status_code == 200
    assert code(client.post(f"/issues/{a}/close", json={"reason": "done"})) == (409, "ISSUE_HAS_ACTIVE_JOB")


def test_closing_a_parent_while_a_child_is_created_never_leaves_an_open_child(client, server, lab):
    for _ in range(5):
        p = make(client, lab)
        close, create = send_concurrently(server, [
            ("POST", f"/issues/{p}/close", {"json": {"reason": "done"}}),
            ("POST", "/issues", {"json": {"project_ids": [lab], "title": "I", "body": "B", "parent_id": p}}),
        ], client.headers)
        assert close.status_code != 500 and create.status_code != 500
        assert not (close.status_code == 200 and create.status_code == 201), "an open child under a closed parent"


def test_two_crossing_moves_at_once_never_make_a_cycle(client, server, lab):
    for _ in range(5):
        a, b = make(client, lab), make(client, lab)
        r1, r2 = send_concurrently(server, [
            ("PATCH", f"/issues/{a}", {"json": {"parent_id": b}}),
            ("PATCH", f"/issues/{b}", {"json": {"parent_id": a}}),
        ], client.headers)
        assert sorted([r1.status_code, r2.status_code]) == [200, 400]
        assert client.get(f"/issues/{a}").status_code == 200 and client.get(f"/issues/{b}").status_code == 200


# --- queries ----------------------------------------------------------------------------------------------------------

def test_list_filters_combine_with_the_old_ones(client, lab):
    p = make(client, lab)
    open_child = make(client, lab, p, title="Needle open")
    closed_child = make(client, lab, p, title="Needle closed")
    client.post(f"/issues/{closed_child}/close", json={"reason": "done"})
    page = client.get("/issues", params={"parent_id": p, "state": "open"}).json()
    assert [i["id"] for i in page["contents"]] == [open_child]
    page = client.get("/issues", params={"parent_id": p, "q": "needle closed"}).json()
    assert [i["id"] for i in page["contents"]] == [closed_child]
    page = client.get("/issues", params={"project_id": lab, "top_level": "true"}).json()
    assert [i["id"] for i in page["contents"]] == [p]
    assert client.get("/issues", params={"parent_id": p, "top_level": "true"}).json()["contents"] == []
    page = client.get("/issues", params={"parent_id": p, "size": 1, "page": 2}).json()
    assert [i["id"] for i in page["contents"]] == [open_child], "newest first, one per page"


def test_list_without_the_new_filters_still_lists_children(client, lab):
    p = make(client, lab)
    c = make(client, lab, p)
    ids = [i["id"] for i in client.get("/issues", params={"project_id": lab}).json()["contents"]]
    assert ids == [c, p]
    assert all("parent_id" in i for i in client.get("/issues", params={"project_id": lab}).json()["contents"])


@pytest.mark.parametrize("params", [{"parent_id": "x"}, {"top_level": "maybe"}, {"parent_id": "1.5"}])
def test_bad_list_filters_are_400(client, params):
    assert client.get("/issues", params=params).status_code == 400


@pytest.mark.parametrize("value", [0, -1, 2**63, 2**64])
def test_listing_children_of_a_missing_or_unstorable_id_is_empty(client, value):
    r = client.get("/issues", params={"parent_id": value})
    assert r.status_code == 200 and r.json()["contents"] == []


def test_detail_lists_only_direct_children_with_id_title_state(client, lab):
    a = make(client, lab)
    b = make(client, lab, a, title="Child")
    make(client, lab, b, title="Grandchild")
    closed = make(client, lab, a, title="Closed")
    client.post(f"/issues/{closed}/close", json={"reason": "dropped"})
    children = client.get(f"/issues/{a}").json()["children"]
    assert [set(c) for c in children] == [{"id", "title", "state"}] * 2
    assert [(c["title"], c["state"]) for c in children] == [("Child", "open"), ("Closed", "closed")]


def test_every_issue_response_has_parent_id(client, lab):
    a = make(client, lab)
    b = client.post("/issues", json={"project_ids": [lab], "title": "I", "body": "B", "parent_id": a}).json()
    assert b["parent_id"] == a
    for r in (client.patch(f"/issues/{b['id']}", json={"title": "T2"}),
              client.post(f"/issues/{b['id']}/close", json={"reason": "done"}),
              client.post(f"/issues/{b['id']}/reopen")):
        assert r.status_code == 200 and r.json()["parent_id"] == a, r.text


def test_a_patch_without_parent_id_keeps_the_parent(client, lab):
    a = make(client, lab)
    b = make(client, lab, a)
    assert client.patch(f"/issues/{b}", json={"title": "Renamed", "project_ids": [lab]}).json()["parent_id"] == a
    assert client.patch(f"/issues/{b}", json={}).json()["parent_id"] == a


def test_null_is_still_refused_for_the_other_fields(client, lab):
    a = make(client, lab)
    for field in ("title", "body", "project_ids"):
        assert client.patch(f"/issues/{a}", json={field: None}).status_code == 400, field


# --- MCP ----------------------------------------------------------------------------------------------------------------

def test_the_tree_over_mcp(client, lab):
    a = mcp(client, "create_issue", {"project_ids": [lab], "title": "A", "body": "B"})
    b = mcp(client, "create_issue", {"project_ids": [lab], "title": "B", "body": "B",
                                      "parent_id": a["id"]})
    assert b["parent_id"] == a["id"]
    detail = mcp(client, "get_issue", {"issue_id": a["id"]})
    assert detail["children"] == [{"id": b["id"], "title": "B", "state": "open"}]
    listed = mcp(client, "list_issues", {"parent_id": a["id"]})["contents"]
    assert [i["id"] for i in listed] == [b["id"]]
    top = mcp(client, "list_issues", {"project_id": lab, "top_level": True})["contents"]
    assert [i["id"] for i in top] == [a["id"]]
    cycle = mcp(client, "update_issue", {"issue_id": a["id"], "parent_id": b["id"]})
    assert cycle.get("isError") and "part of it" in cycle["text"]  # MCP errors carry the message, not the code
    shut = mcp(client, "close_issue", {"issue_id": a["id"], "reason": "done"})
    assert shut.get("isError") and "is open" in shut["text"]
    detached = mcp(client, "update_issue", {"issue_id": b["id"], "parent_id": None})
    assert detached["parent_id"] is None and parent_of(client, b["id"]) is None


def test_mcp_tool_schemas_offer_parent_id_and_top_level(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert "parent_id" in tools["create_issue"]["inputSchema"]["properties"]
    assert "parent_id" in tools["update_issue"]["inputSchema"]["properties"]
    assert {"parent_id", "top_level"} <= set(tools["list_issues"]["inputSchema"]["properties"])


# --- security -----------------------------------------------------------------------------------------------------------

def test_without_a_token_the_tree_is_neither_read_nor_changed(client, anonymous_client, lab):
    a = make(client, lab)
    b = make(client, lab)
    assert anonymous_client.get(f"/issues/{a}").status_code == 401
    assert anonymous_client.get("/issues", params={"parent_id": a}).status_code == 401
    assert anonymous_client.patch(f"/issues/{b}", json={"parent_id": a}).status_code == 401
    assert anonymous_client.post("/issues", json={"project_ids": [lab], "title": "I", "body": "B",
                                                  "parent_id": a}).status_code == 401
    assert parent_of(client, b) is None and client.get(f"/issues/{a}").json()["children"] == []


def test_a_read_token_cannot_move_issues(client, server, lab):
    from lib.client import client as make_client
    r = client.post("/auth/tokens", json={"name": unique("ro"), "scope": "read"})
    assert r.status_code == 201, r.text
    a, b = make(client, lab), make(client, lab)
    with make_client(server, {"Authorization": f"Bearer {r.json()['token']}"}) as ro:
        assert ro.get(f"/issues/{a}").status_code == 200
        assert ro.patch(f"/issues/{b}", json={"parent_id": a}).status_code == 403
    assert parent_of(client, b) is None
