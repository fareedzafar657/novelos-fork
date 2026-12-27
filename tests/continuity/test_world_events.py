"""T25 uses invented paper-pilot records only."""

import pytest

from server.models.world_events import World
from server.services.chronology import evaluate


def record(key, **data):
    return {"id": key, "label": key, "evidence": f"card {key}", **data}


def event(key, kind, date, **data):
    return record(key, kind=kind, earliest=date, **data)


def pilot(day="07"):
    return {
        "events": [
            event("birth", "birth", "0000-10-10T00:00", order=9),
            event("leave", "departure", f"0012-10-{day}T08:00", order=1),
            event("cutoff", "deadline", "0012-10-10T12:00", order=3),
            event("exam", "event", "0012-10-11T12:00", order=4),
            event("lesson", "lesson", "0012-10-09T12:00", order=2),
        ],
        "places": [record("post"), record("east", aliases=["East Arch"], until="0013-01-01T00:00"),
                   record("bridge", kind="landmark")],
        "routes": [record("road", origin="post", destination="east", minimum=2880, maximum=4320, via=["bridge"])],
        "journeys": [record("team", departure="leave", route="road", birth="birth", registration="cutoff",
                            exam="exam", lesson="lesson", courier=360)],
    }


def trip(data):
    return evaluate(World.model_validate(data), {})["journeys"][0]


def test_t1_t2_separate_clocks():
    early = evaluate(World.model_validate(pilot()), {})
    assert early["narrative"][0] == "leave" and early["chronological"][0]["id"] == "birth"
    first = early["journeys"][0]
    assert first["arrival"] == ["0012-10-09T08:00", "0012-10-10T08:00"]
    assert first["ages"] == [11, 12] and first["checks"]["registration"]["guaranteed"]
    assert first["checks"]["lesson"]["status"] == "possible" and not first["checks"]["lesson"]["guaranteed"]
    late = pilot("09")
    second = trip(late)
    assert second["ages"] == [12, 12] and second["arrival"] == ["0012-10-11T08:00", "0012-10-12T08:00"]
    assert second["delivery_window"] == ["0012-10-11T14:00", "0012-10-12T14:00"]
    checks = second["checks"]
    assert checks["exam"]["status"] == "possible" and not checks["exam"]["guaranteed"]
    for name in ("registration", "eligibility", "report by exam"):
        assert checks[name]["status"] == "impossible" and "card road" in checks[name]["evidence"]
    late["journeys"][0]["exception"] = {"scope": "registration", "reason": "Advance entry", "evidence": "Permit 4"}
    changed = trip(late)
    assert changed["checks"]["eligibility"]["status"] == "possible"
    assert changed["arrival"] == second["arrival"] and changed["checks"]["registration"] == checks["registration"]


def test_gate_distance_era_and_detour():
    data = pilot()
    route = data["routes"][0]
    route.update(minimum=4680, maximum=6120)
    assert trip(data)["checks"]["registration"]["status"] == "impossible"
    route.update(minimum=3600, maximum=4320)
    assert trip(data)["checks"]["registration"]["guaranteed"]
    assert trip(data)["checks"]["lesson"]["status"] == "impossible"
    route.update(minimum=None, maximum=None, slow=5, fast=10)
    assert trip(data)["status"] == "uncertain"
    route.update(distance=40, closes="0012-10-07T12:00")
    assert trip(data)["status"] == "uncertain"
    route["reopens"] = "0012-10-07T15:00"
    assert trip(data)["arrival"] == ["0012-10-07T15:00", "0012-10-07T16:00"]
    route.update(gate_after=240, rest=30)
    assert trip(data)["arrival"] == ["0012-10-07T15:30", "0012-10-07T19:30"]
    data["places"][2]["until"] = "0012-10-07T08:00"
    assert trip(data)["status"] == "impossible"


def test_noon_closure_after_rest():
    data = pilot()
    road = data["routes"][0]
    road.update(minimum=300, maximum=420, rest=30, gate_after=210, gate_latest=270)
    data["events"][2]["earliest"] = "0012-10-07T15:00"
    before = trip(data)
    assert before["checks"]["registration"]["margin"] == [-30, 90]
    assert before["arrival"] == ["0012-10-07T13:30", "0012-10-07T15:30"]
    road.update(closes="0012-10-07T12:00")
    assert trip(data)["status"] == "uncertain" and "13:30" in trip(data)["reason"]
    road.update(reopens="0012-10-07T14:00")
    assert trip(data)["arrival"] == ["0012-10-07T13:30", "0012-10-07T17:00"]


def test_prerequisites_and_testimony():
    events = [
        event("arrival", "arrival", "0012-10-11T09:00"),
        event("account", "testimony", "0012-10-11T10:00", actor="Nao", about="arrival"),
        event("entry", "registration", "0012-10-10T10:00", requires=["arrival"]),
        event("report", "deadline", "0012-10-11T15:00"),
        event("read", "read", "0012-10-11T16:00", actor="Teacher", about="report"),
        event("a", "event", None, requires=["b"]),
        event("b", "event", None, requires=["a"]),
    ]
    rows = evaluate(World.model_validate({"events": events}), {})["chronological"]
    by_id = {row["id"]: row for row in rows}
    assert by_id["entry"]["status"] == "impossible"
    assert "Reported" in by_id["account"]["reason"]
    assert all(by_id[k]["status"] == "uncertain" for k in ("read", "a", "b"))
    events[3].update(kind="delivery", actor="Teacher")
    assert evaluate(World.model_validate({"events": events}), {})["chronological"][4]["status"] == "possible"


@pytest.mark.parametrize(("name", "resource"), [("Echo", "focus"), ("Glide", "fuel")])
def test_capability_history(name, resource):
    base = {"skill": "skill", "training": "course", "completed": 60, "access": True, "counter": "none"}
    data = {
        "events": [event("course", "training", "0012-10-07T08:00", actor="A"),
                   event("start", "use", "0012-10-07T09:00", actor="A"),
                   event("next", "use", "0012-10-07T09:15", actor="A")],
        "skills": [record("skill", label=name, training=60, access="pass", resource=resource, cost=4,
                          recovery=30, counters=["wall"])],
        "uses": [record("one", event="start", available=5, **base),
                 record("two", event="next", previous="one", **base)],
    }

    def checks():
        return evaluate(World.model_validate(data), {})["uses"]

    first, second = checks()
    assert first["remaining"] == 1 and first["status"] == "possible"
    assert second["checks"]["resource"]["status"] == second["checks"]["recovery"]["status"] == "impossible"
    data["uses"][1].update(restored=3, exception={"scope": "recovery", "reason": "Emergency aid", "evidence": "note"})
    assert checks()[1]["status"] == "possible"
    data["uses"][1]["counter"] = "wall"
    assert checks()[1]["status"] == "impossible"
    data["uses"][0]["interrupted"] = True
    assert checks()[0]["status"] == "impossible"
    data["uses"][0].update(interrupted=False, training=None)
    assert checks()[0]["status"] == "uncertain"
    data["uses"][0]["access"] = False
    assert checks()[0]["status"] == "impossible"


def test_timeline_api_isolation_and_preview(client, project):
    url = "/api/projects/" + project["id"] + "/timeline"
    body = {"world": pilot(), "query": "East Arch", "at": "0012-10-09T00:00"}
    preview = client.post(url + "/preview", json=body)
    assert preview.is_success, preview.text
    assert [m["id"] for m in preview.json()["matches"]] == ["east", "road"]
    assert not client.get(url).json()["world"]["events"]
    assert client.post(url, json=body).json()["revision"] == 1
    assert client.post(url, json=body).status_code == 409
    response = client.post(url, json={**body, "world": pilot("09"), "variant": "late", "at": "0013-10-01T00:00"})
    assert not response.json()["matches"]
    assert client.get(url).json()["report"]["journeys"][0]["ages"] == [11, 12]
    assert client.get(url + "?variant=late").json()["report"]["journeys"][0]["ages"] == [12, 12]
    other = client.post("/api/projects", json={"title": "Other"}).json()
    assert not client.get("/api/projects/" + other["id"] + "/timeline").json()["world"]["events"]
    body["world"]["events"][0]["earliest"] = "0000-02-31T00:00"
    assert client.post(url + "/preview", json=body).status_code == 422


def test_pinned_world_and_director_anchor(client, project):
    root = "/api/projects/" + project["id"]
    config = {"format_version": 1, "name": "Pilot", "world": {"places": pilot()["places"]}}
    release = client.post("/api/universes", json=config).json()
    link = {"release_id": release["id"]}
    preview = client.post(root + "/universe/preview", json=link).json()
    client.put(root + "/universe", json={**link, "confirmation": preview["confirmation"]}).raise_for_status()
    url = root + "/timeline"
    assert client.get(url).json()["world"]["places"][0]["id"] == "post"
    ch = client.post(root + "/chapters", json={"text": "Early draft"}).json()
    world = pilot("09")
    world["events"][1].update(chapter=ch["id"], revision=ch["revision"])
    client.post(url, json={"world": world}).raise_for_status()
    payload = {"action": "save", "chapter_id": ch["id"], "revision": ch["revision"],
               "plan": {"title": "Travel", "units": [{"id": "one", "text": "Arrival", "words": 100}]}}
    plan = client.post(root + "/chapters/1/writing/plan", json=payload)
    assert plan.is_success, plan.text
    assert plan.json()["evidence"] and "Timeline" in plan.text and "card road" not in plan.text
