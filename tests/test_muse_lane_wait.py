"""Nhiều luồng Muse cùng hết tài khoản: không được cùng ngồi chờ một tài khoản đang tạm nghỉ."""

from __future__ import annotations

import time
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication

from features.generation.application.muse_accounts import MuseAccountManager
from providers.muse.account_store import MuseAccountStore

_app = QCoreApplication.instance() or QCoreApplication([])


def _lanes(tmp_path, n=3):
    store = MuseAccountStore(tmp_path)
    for name in ("A", "B", "C", "X", "Y"):
        store.add(name)
    browser = SimpleNamespace(profile=None)
    first = MuseAccountManager(store, browser, SimpleNamespace())
    lanes = [first]
    for i in range(2, n + 1):
        lanes.append(MuseAccountManager(
            store, browser, SimpleNamespace(), slot=f"lane{i}_id", lane_name=f"Muse {i}", lane_index=i, share_with=first,
        ))
    for lane in lanes:
        lane.peers = [m for m in lanes if m is not lane]
        lane.in_use = lambda: True
    by_name = {a.name: a for a in store.accounts}
    # Mỗi luồng đang dùng một tài khoản đã hết lượt (khóa tới tuần sau); X và Y chỉ tạm nghỉ vài phút.
    week = time.time() + 7 * 86400
    for lane, name in zip(lanes, ("A", "B", "C")):
        lane.current_id = by_name[name].id
        by_name[name].video_limit_until = week
    return store, lanes, by_name


def _wait(lane):
    calls = []
    started = lane._wait_cooldown(lambda ok, msg, switched: calls.append(ok), False)
    return started, lane._wait_account_id


def test_lanes_do_not_wait_for_same_account(tmp_path):
    _, lanes, acc = _lanes(tmp_path)
    now = time.time()
    lanes[0]._cooldown[acc["X"].id] = now + 300
    lanes[0]._cooldown[acc["Y"].id] = now + 600

    assert _wait(lanes[2]) == (True, acc["X"].id)
    # Luồng sau không chờ X nữa (luồng 3 đã giữ chỗ) mà chờ Y.
    assert _wait(lanes[0]) == (True, acc["Y"].id)
    # Hết tài khoản để chờ: luồng 2 không chờ (sẽ rút lui, hai luồng kia tạo tiếp).
    assert _wait(lanes[1]) == (False, "")
    for lane in lanes:
        lane.cancel_wait()


def test_waiting_account_is_avoided_and_released(tmp_path):
    _, lanes, acc = _lanes(tmp_path)
    lanes[0]._cooldown[acc["X"].id] = time.time() + 300
    assert _wait(lanes[1]) == (True, acc["X"].id)
    assert acc["X"].id in lanes[0].peer_account_ids()
    # Luồng ưu tiên hơn không phải nhường tài khoản luồng sau đang chờ (chỉ nhường tài khoản đang dùng).
    assert acc["X"].id not in lanes[2].peer_account_ids(higher_only=True)
    lanes[1].cancel_wait()
    assert lanes[1]._wait_account_id == ""
    assert acc["X"].id not in lanes[0].peer_account_ids()
