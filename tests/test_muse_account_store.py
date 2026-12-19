import json

from providers.muse.account_store import MuseAccountStore


def test_remove_all_accounts_marks_profiles_for_cleanup(tmp_path):
    store = MuseAccountStore(tmp_path)
    first = store.add("Muse 1")
    second = store.add("Muse 2")
    store.lane2_id = first.id
    store.lane3_id = second.id
    store.save()

    assert store.remove_all() == 2
    assert store.accounts == []
    assert store.current_id == ""
    assert store.lane2_id == ""
    assert store.lane3_id == ""
    assert store.trash == [first.profile, second.profile]

    saved = json.loads(store.path.read_text(encoding="utf-8"))
    assert saved["accounts"] == []
    assert saved["trash"] == [first.profile, second.profile]
