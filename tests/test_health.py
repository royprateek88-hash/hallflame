"""Network health: the pill's network icon (good / slow / offline / connecting)."""

import asyncio

from hallflame.voice.health import NetHealth, connect_ms


def _health():
    seen = []
    return NetHealth(lambda s, d: seen.append((s, d))), seen


def test_starts_connecting_then_good():
    h, seen = _health()
    assert h.state == "connecting"
    h.session_up()
    h.probe(80)
    assert h.state == "good"
    assert seen[0][0] == "good"


def test_slow_network_from_probes():
    h, _ = _health()
    h.session_up()
    for ms in (700, 650, 900):
        h.probe(ms)
    assert h.state == "slow" and "ms" in h.detail
    for ms in (60, 70, 65):
        h.probe(ms)
    assert h.state == "good"


def test_slow_replies_count_even_with_a_fast_probe():
    h, _ = _health()
    h.session_up()
    h.probe(50)
    h.reply(6.0)
    assert h.state == "good"          # one slow answer can be the model thinking
    h.reply(5.5)
    assert h.state == "slow"


def test_offline_after_failed_probes_or_lost_session():
    h, _ = _health()
    h.session_up()
    h.probe(None)
    assert h.state == "good"          # one lost probe isn't an outage
    h.probe(None)
    assert h.state == "offline"
    h.probe(40)
    assert h.state == "good"
    h.session_down()
    assert h.state == "offline" and "Reconnecting" in h.detail
    h.session_up()
    assert h.state == "good"


def test_probe_to_a_closed_port_fails_fast():
    assert asyncio.run(connect_ms("127.0.0.1", port=9, timeout=1.0)) is None
