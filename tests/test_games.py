from core.accounts import Vault, new_key
from core.db import AccountGame, Address, Game, key_check, make_session_factory, utcnow
from core.games import (add_to_game, backfill_from_labels, bundles, delete_game, folder_stats, games_by_account,
                        get_or_create, having_all, remove_from_game, rename, set_games)


def setup():
    s = make_session_factory("sqlite://")()
    accs = [Address(email=f"a{i}@x.org", status="available", account_created_at=utcnow()) for i in range(5)]
    s.add_all(accs); s.commit()
    set_games(s, accs[0], ["FC 26", "GTA V"])
    set_games(s, accs[1], ["gta v", "  FC   26 "])        # same games, typed differently
    set_games(s, accs[2], ["FC 26"])
    set_games(s, accs[3], ["Spider-Man 2", "GTA V"])
    s.commit()
    return s, accs


def test_names_are_matched_case_and_space_insensitively():
    s, _ = setup()
    assert sorted(g.name for g in s.query(Game)) == ["FC 26", "GTA V", "Spider-Man 2"]


def test_bundles_group_exact_combinations_automatically():
    s, accs = setup()
    titles = {b["title"]: len(b["ids"]) for b in bundles(s)}
    assert titles == {"FC 26 + GTA V": 2, "FC 26": 1, "GTA V + Spider-Man 2": 1, "No games yet": 1}
    assert bundles(s)[-1]["title"] == "No games yet"
    # adding a game moves the account to another bundle on its own
    set_games(s, accs[2], ["FC 26", "GTA V"]); s.commit()
    assert {b["title"]: len(b["ids"]) for b in bundles(s)}["FC 26 + GTA V"] == 3


def test_game_folders_and_search_for_all_of_several_games():
    s, accs = setup()
    fc, gta = get_or_create(s, "fc 26"), get_or_create(s, "GTA V")
    st = folder_stats(s)
    assert st[fc.id]["total"] == 3 and st[gta.id]["total"] == 3 and st[fc.id]["ready"] == 3
    both = {aid for (aid,) in s.query(having_all(s, [fc.id, gta.id]))}
    assert both == {accs[0].id, accs[1].id}


def test_rename_into_existing_name_merges_folders():
    s, accs = setup()
    typo = get_or_create(s, "Spiderman 2"); add_to_game(s, typo, [accs[4].id]); s.commit()
    kept = rename(s, typo, "spider-man 2"); s.commit()
    assert kept.name == "Spider-Man 2" and s.query(Game).count() == 3
    assert "Spider-Man 2" in games_by_account(s)[accs[4].id]


def test_delete_folder_keeps_accounts_and_remove_works():
    s, accs = setup()
    gta = get_or_create(s, "GTA V")
    assert remove_from_game(s, gta, [accs[0].id]) == 1
    delete_game(s, gta); s.commit()
    assert s.query(Address).count() == 5 and s.query(AccountGame).filter_by(game_id=gta.id).count() == 0


def test_old_labels_become_folders_once():
    s = make_session_factory("sqlite://")()
    s.add_all([Address(email="l1@x.org", label="EA FC 26"), Address(email="l2@x.org", label="ea fc 26"),
               Address(email="l3@x.org")]); s.commit()
    assert backfill_from_labels(s) == 2 and backfill_from_labels(s) == 0
    assert [g.name for g in s.query(Game)] == ["EA FC 26"]


def test_key_check_spots_a_changed_key():
    s = make_session_factory("sqlite://")()
    old = Vault(new_key())
    s.add(Address(email="k@x.org", password_enc=old.lock("pw123456"))); s.commit()
    assert key_check(s, old) == (1, 0)
    assert key_check(s, Vault(new_key())) == (1, 1)
    assert key_check(s, Vault("")) == (1, 1)
