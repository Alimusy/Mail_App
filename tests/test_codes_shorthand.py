from core.accounts import Vault, new_key
from core.codes import counts, mark_used, next_code, set_codes, all_codes
from core.db import Address, make_session_factory
from core.shorthand import load, save, split


def test_codes_hand_out_in_order_and_count_down():
    s, v = make_session_factory("sqlite://")(), Vault(new_key())
    a = Address(email="a@x.org"); s.add(a); s.commit()
    assert set_codes(s, v, a, ["PM6f8S", "stBqJq", "PM6f8S", ""]) == 2; s.commit()
    assert counts(s, [a.id]) == {a.id: (2, 2)}
    bc, code = next_code(s, v, a.id); assert code == "PM6f8S"
    mark_used(s, bc, "Tobi"); s.commit()
    assert next_code(s, v, a.id)[1] == "stBqJq" and counts(s, [a.id])[a.id] == (1, 2)
    set_codes(s, v, a, ["NEW111", "NEW222"]); s.commit()   # replacing keeps used history
    assert counts(s, [a.id])[a.id] == (2, 3)
    assert [c["code"] for c in all_codes(s, v, a.id)] == ["PM6f8S", "NEW111", "NEW222"]


def test_shorthand_splits_combined_codes():
    m = {"gw": "God of War", "gt": "Ghost of Tsushima", "mk11": "Mortal Kombat 11", "mkxl": "Mortal Kombat XL",
         "all": "God of War; Ghost of Tsushima"}
    assert split("gwmk11", m) == (["God of War", "Mortal Kombat 11"], "")
    assert split("gtmkxl", m) == (["Ghost of Tsushima", "Mortal Kombat XL"], "")
    assert split("allmk11", m) == (["God of War", "Ghost of Tsushima", "Mortal Kombat 11"], "")
    assert split("FC 26", m, ["FC 26"]) == (["FC 26"], "")
    games, unknown = split("gwzz9", m)
    assert games == [] and unknown == "zz9"


def test_shorthand_saved_in_app():
    s = make_session_factory("sqlite://")()
    save(s, {"GW": "God of War", "mk 11": "Mortal Kombat 11", "x": ""})
    assert load(s) == {"gw": "God of War", "mk11": "Mortal Kombat 11"}


def test_business_codes_are_built_in():
    assert split("gtgwmkxl", {}) == (["GTA V", "God of War", "Mortal Kombat XL"], "")
    assert split("allmk11", {}) == (["All", "Mortal Kombat 11"], "")
    assert split("codassvalwatl", {})[0] == ["Call of Duty Cold War", "Assassin's Creed Valhalla", "Watch Dogs Legion"]
    assert split("specialpack3", {}) == (["Special Pack 3"], "")
    assert split("fc26gtmk11nfs", {})[1] == ""


def test_brothers_codes_are_built_in():
    assert split("gwmkxlnfs", {}) == (["God of War", "Mortal Kombat XL", "Need for Speed Payback"], "")
    assert split("allmk11", {}) == (["All", "Mortal Kombat 11"], "")
    assert split("codassvalwatl", {})[0] == ["Call of Duty Cold War", "Assassin's Creed Valhalla", "Watch Dogs Legion"]
    assert split("gt", {"gt": "Ghost of Tsushima"}) == (["Ghost of Tsushima"], "")  # the app table still wins
