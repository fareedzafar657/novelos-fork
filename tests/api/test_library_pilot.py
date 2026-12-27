"""Rebuild a synthetic library and verify the same correction in both book orders."""

import pytest
from test_language_profiles import PAIR, unit
from test_release_policy import FACT, apply, approve, confirmed, link, ok, publish, submit
from test_source_isolation import REF, book, register
from test_universe_membership import BOOKS, LIB, OTHER, STARTER

# Each row is one independently locatable passage from a fictional edition.
PASSAGES = [
    ("People", "Vale", "scout"),
    ("People", "Opal", "guide"),
    ("People", "Ash", "guard"),
    ("People", "Rain", "medic"),
    ("People", "Pine", "courier"),
    ("Techniques", "Glass Step", "silent movement"),
    ("Techniques", "Beacon", "signal"),
    ("Techniques", "Veil", "concealment"),
    ("Groups", "Watch", "patrol"),
    ("Places", "Ridge", "north"),
    ("Places", "Quay", "east"),
    ("Events", "Departure", "T1"),
    ("Events", "Crossing", "T2"),
    ("Events", "Disclosure", "T3"),
    ("Events", "Rescue", "T4"),
    ("Events", "Return", "T5"),
    ("Secrets", "Signal", "two bells"),
]


def snapshot(client, release, claims):
    view = ok(client.get(f"{LIB}/releases/{release}/evidence"))
    assert not view["unavailable"]
    versions = view["manifest"]["versions"]
    accounts = {a["id"]: a for f in view["facts"].values() for a in f["accounts"]}
    assert accounts.keys() == versions.keys() == {c["id"] for c in claims}
    for claim in claims:
        account = accounts[claim["id"]]
        version = versions[claim["id"]]
        assert account["receipt"] == version["receipt"] == claim["receipt"]
        assert account["revision"] == version["revision"] == claim["revision"]
        assert account["position"] == claim["position"] and account["position"]
        assert account["value"] == claim["value"]
        assert account["decisions"][version["decision"] - 1]["action"] == "approve"
    return view


def build_pilot(client, project, order):
    base = ok(client.post(LIB, json=dict(STARTER, name="Training library")))
    uid = base["universe_id"]
    url = f"{LIB}/{uid}/evidence"
    root = "/api/sources/library/" + uid

    def passage(family, page, revision="1"):
        meta = dict(REF, family=family, title="Synthetic " + family, revision=revision,
                    destination="candidate", locator=f"p. {page}")
        return ok(register(client, root, meta))["id"]

    def record(page, family="manga", revision="1", **fields):
        domain, subject, value = PASSAGES[page - 1]
        data = {"domain": domain, "subject": subject, "attribute": "description", "value": value}
        return submit(client, url, passage(family, page, revision), **(data | fields))

    claims = [record(i, aliases=["Twin"] if i <= 2 else ["Glass-Step"] if i == 6 else [])
              for i in range(1, len(PASSAGES) + 1)]
    scout, technique, ridge = claims[0], claims[5], claims[9]
    copy = record(1, "wiki", copied_from=scout["id"])
    conflict = record(10, "guide", value="south")
    date = record(12, "fan compilation", attribute="date", value="spring", unseen="Missing calendar")
    origin = unit(client, root, "夕暮れ", "Alpha")
    reference = unit(client, root, "Twilight", "Beta")
    ok(client.post(root + "/language/compare", json=dict(PAIR, origin=origin, reference=reference)))
    reading, = ok(client.get(root + "/language/history"))
    gloss = submit(client, url, **origin, translation=reading["id"], domain="Events",
                   subject="Departure", attribute="reading", value="Dusk")
    alternate = submit(client, url, **reference, domain="Events", subject="Departure",
                       attribute="reading", value="Twilight")
    claims.extend([copy, conflict, date, alternate])
    batch = confirmed(client, url, ids=[alternate["id"], gloss["id"]], action="approve")
    assert client.post(url + "/decide", json=batch).status_code == 422
    approve(client, url, *claims)
    approve(client, url, gloss)
    claims.append(gloss)
    first = publish(client, url)
    original = snapshot(client, first, claims)
    assert original["facts"][scout["fact"]]["support"] == 1
    assert copy["origin"] == scout["origin"]
    readings = original["facts"][gloss["fact"]]
    assert readings["status"] == "disputed" and readings["value"] is None
    assert {a["value"] for a in readings["accounts"]} == {"Dusk", "Twilight"}

    paths = {name: link(client, name, first) for name in order}
    control = link(client, "Automatic", first)
    apply(client, control, "auto")
    apply(client, paths["A"], "pinned")
    apply(client, paths["B"], "manual")
    apply(client, paths["B"], "override", fact=technique["fact"], value="requires training")
    other = link(client, "Unrelated", ok(client.post(LIB, json=OTHER))["id"])
    private = ok(register(client, book(project), dict(REF, family="fanfiction", destination="reading")))
    assert client.post(url + "/claims", json=dict(FACT, receipt=private["id"])).status_code == 404

    correction = record(6, revision="2", replaces=technique["id"], basis="retcon",
                        value="quiet movement", aliases=["Glass-Step"])
    approve(client, url, correction)
    second = publish(client, url)
    assert snapshot(client, first, claims) == original
    snapshot(client, second, [*claims, correction])
    assert ok(client.get(control))["current"] == second
    assert apply(client, paths["B"], "defer")["current"] == first
    assert apply(client, paths["B"], "adopt")["current"] == second
    return paths, other, first, second, date, ridge, technique, conflict


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_library_pilot(client, project, order):
    paths, other, first, second, date, ridge, technique, conflict = build_pilot(client, project, order)
    for name in order:
        path = paths[name]
        state = ok(client.get(path))
        assert state["current"] == (first if name == "A" else second)
        facts = state["facts"]
        assert facts[date["fact"]]["status"] == "indirect"
        assert facts[ridge["fact"]]["status"] == "disputed"
        skill = facts[technique["fact"]]
        assert skill["value"] == ("silent movement" if name == "A" else "quiet movement")
        if name == "B":
            assert skill["override"]["value"] == "requires training"
            chosen = apply(client, path, "prefer", fact=ridge["fact"], claim=conflict["id"])
            assert chosen["facts"][ridge["fact"]]["value"] == "south"
            assert ok(client.get(paths["A"]))["facts"][ridge["fact"]]["value"] is None
            assert apply(client, path, "reset", fact=ridge["fact"])["facts"][ridge["fact"]]["value"] is None
        else:
            assert skill["override"] is None
        assert ok(client.post(path + "/resolve", json={"name": "Twin"}))["status"] == "ambiguous"
        for spelling in ("Glass Step", "Glass-Step"):
            assert ok(client.post(path + "/resolve", json={"name": spelling}))["subjects"] == ["Glass Step"]
        lookup = path.removesuffix("/evidence") + "/universe/resolve"
        assert ok(client.post(lookup, json={"alias": "Konoha"}))["target"] == "Konohagakure"
    lookup = other.removesuffix("/evidence") + "/universe/resolve"
    assert ok(client.post(lookup, json={"alias": "Konoha"}))["target"] == "A passenger"
    assert not ok(client.get(other))["facts"]
    assert ok(client.get(BOOKS + "/" + project["id"]))["universe"] is None
