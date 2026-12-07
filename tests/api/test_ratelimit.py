"""U2a.8: giới hạn đăng nhập sai (bộ nhớ, đồng hồ giả)."""

from co2.api.ratelimit import LoginLimiter

KEY = ("alice", "10.0.0.1")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(max_failures=3, window=60.0):
    clock = Clock()
    return LoginLimiter(max_failures, window, clock), clock


def test_allows_until_limit_reached():
    lim, _ = make()
    for _ in range(3):
        assert lim.retry_after(KEY) == 0
        lim.record_failure(KEY)
    assert lim.retry_after(KEY) > 0  # lần thứ 4 bị chặn


def test_retry_after_counts_down_and_expires():
    lim, clock = make(window=60.0)
    for _ in range(3):
        lim.record_failure(KEY)
    assert 59 <= lim.retry_after(KEY) <= 61
    clock.now += 30
    assert 29 <= lim.retry_after(KEY) <= 31
    clock.now += 31
    assert lim.retry_after(KEY) == 0


def test_window_slides_old_failures_drop_off():
    lim, clock = make(max_failures=3, window=60.0)
    lim.record_failure(KEY)
    clock.now += 40
    lim.record_failure(KEY)
    lim.record_failure(KEY)
    assert lim.retry_after(KEY) > 0
    clock.now += 21  # lần sai đầu (cách 61 s) ra khỏi cửa sổ
    assert lim.retry_after(KEY) == 0


def test_reset_clears_failures():
    lim, _ = make()
    for _ in range(3):
        lim.record_failure(KEY)
    lim.reset(KEY)
    assert lim.retry_after(KEY) == 0


def test_keys_are_independent():
    lim, _ = make()
    for _ in range(3):
        lim.record_failure(KEY)
    assert lim.retry_after(("alice", "10.0.0.2")) == 0
    assert lim.retry_after(("bob", "10.0.0.1")) == 0


def test_memory_is_bounded(monkeypatch):
    monkeypatch.setattr("co2.api.ratelimit._MAX_KEYS", 5)
    lim, _ = make()
    for i in range(50):
        lim.record_failure((f"user{i}", "ip"))
    assert len(lim._failures) <= 5
