import threading

from src.background_sync import BackgroundSync


def test_requests_during_active_sync_are_coalesced():
    entered = threading.Event()
    release = threading.Event()
    repeated = threading.Event()
    calls = []

    def sync():
        calls.append(threading.current_thread().name)
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
        else:
            repeated.set()

    with BackgroundSync(sync, 3600) as worker:
        try:
            assert entered.wait(1)
            for _ in range(100):
                worker.request()
        finally:
            release.set()
        assert repeated.wait(1)

    assert calls == ["photo-sync", "photo-sync"]
    assert not worker._thread.is_alive()


def test_periodic_retry_survives_failure(caplog):
    retried = threading.Event()
    calls = []

    def sync():
        calls.append(True)
        if len(calls) == 1:
            raise OSError("offline")
        retried.set()

    with BackgroundSync(sync, 0.01):
        assert retried.wait(1)

    assert "Background sync failed" in caplog.text
