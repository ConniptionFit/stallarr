"""Every client method against a fake WebUI at four qBittorrent releases (K-02).

These fail on main for Q-01 (editTracker on 5.2+), Q-02 (setShareLimits on
5.3+) and Q-03 (a rejected add up to 5.1), which the old fakes accepted.
"""

import pytest
from fake_qbit import VERSIONS, FakeQbit

from stallarr.clients.base import ClientError
from stallarr.utils import bencode

H = "a" * 40


def torrent_bytes(name: str = "x") -> tuple[bytes, str]:
    from stallarr.utils import infohash_from_torrent

    data = bencode({b"announce": b"https://t.example/announce", b"info": {b"name": name.encode(), b"length": 1, b"piece length": 16384, b"pieces": b"\0" * 20}})
    return data, infohash_from_torrent(data)


async def connected(version: str, **kw):
    fake = FakeQbit(version, **kw)
    client = fake.client()
    await client.connect()
    return fake, client


@pytest.mark.parametrize("version", VERSIONS)
async def test_login_and_listing(version):
    fake, client = await connected(version)
    fake.add(H)
    torrents = await client.list_torrents()
    assert [t.infohash for t in torrents] == [H]
    assert torrents[0].trackers_known and torrents[0].trackers


@pytest.mark.parametrize("version", VERSIONS)
async def test_wrong_password_is_a_clear_failure(version):
    client = FakeQbit(version).client()
    client._cfg.password = "nope"
    with pytest.raises(ClientError, match="login failed"):
        await client._login()


@pytest.mark.parametrize("version", VERSIONS)
async def test_stale_cookie_does_not_hide_a_failed_login(version):
    _fake, client = await connected(version)
    client._cfg.password = "changed"
    with pytest.raises(ClientError, match="login failed"):
        await client._login()


@pytest.mark.parametrize("version", VERSIONS)
async def test_pause_and_resume(version):
    fake, client = await connected(version)
    fake.add(H)
    await client.pause(H)
    assert fake.torrents[H]["state"] == "stoppedUP"
    await client.resume(H)
    assert fake.torrents[H]["state"] == "uploading"


@pytest.mark.parametrize("version", VERSIONS)
async def test_replace_tracker(version):
    """Q-01: 5.2+ answers 400 unless `url` is sent."""
    fake, client = await connected(version)
    fake.add(H)
    old = fake.trackers[H][0]["url"]
    await client.replace_tracker(H, old, "https://tracker.example/announce/NEW")
    assert fake.trackers[H][0]["url"].endswith("/NEW")


@pytest.mark.parametrize("version", VERSIONS)
async def test_set_share_limits(version):
    """Q-02: 5.3+ also requires shareLimitsMode."""
    fake, client = await connected(version)
    fake.add(H)
    await client.set_share_limits(H, ratio=-1, seeding_minutes=-1, inactive_minutes=-1)
    assert fake.torrents[H]["ratio_limit"] == -1
    assert fake.torrents[H]["seeding_time_limit"] == -1


@pytest.mark.parametrize("version", VERSIONS)
async def test_share_limits_echo_the_torrents_own_action(version):
    fake, client = await connected(version)
    fake.add(H)
    if fake.v >= (5, 2, 0):
        fake.torrents[H]["share_limit_action"] = "Remove"
    await client.set_share_limits(H, ratio=2.0)
    if fake.v >= (5, 2, 0):
        assert fake.torrents[H]["share_limit_action"] == "Remove"


async def test_share_limits_for_a_missing_torrent_send_nothing():
    fake, client = await connected("5.3.1")
    with pytest.raises(ClientError):
        await client.set_share_limits(H, ratio=-1)
    assert fake.called("/torrents/setShareLimits") == []


@pytest.mark.parametrize("version", VERSIONS)
async def test_add_torrent(version):
    fake, client = await connected(version)
    data, infohash = torrent_bytes()
    await client.add_torrent_file(data, category="stallarr", tags=["t"], unlimited_share=True)
    assert infohash in fake.torrents
    assert fake.torrents[infohash]["ratio_limit"] == -1
    assert fake.torrents[infohash]["inactive_seeding_time_limit"] == -1


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_rejected_add_raises(version):
    """Q-03: up to 5.1 a refusal is HTTP 200 "Fails."; 5.2+ is 409."""
    fake, client = await connected(version)
    data, infohash = torrent_bytes()
    fake.add(infohash)
    with pytest.raises(ClientError):
        await client.add_torrent_file(data)


@pytest.mark.parametrize("version", VERSIONS)
async def test_tags_trackers_delete_and_export(version):
    fake, client = await connected(version)
    fake.add(H)
    await client.add_tags(H, ["a", "b"])
    await client.remove_tags(H, ["a"])
    await client.add_tracker(H, "https://x.example/announce")
    await client.remove_trackers(H, ["https://x.example/announce"])
    await client.reannounce(H)
    await client.recheck(H)
    fake.exports[H] = b"d4:infod4:name1:xee"
    assert (await client.export_torrent(H)).startswith(b"d")
    await client.delete(H)
    assert await client.get_torrent(H) is None
    assert await client.free_space() is not None
    assert await client.connection_status() == "connected"


async def test_a_failed_tracker_call_marks_trackers_unknown():
    """Q-06: an empty tracker list must not read as a healthy torrent."""
    fake, client = await connected("4.6.7")
    fake.add(H)
    fake.fail_trackers_for.add(H)
    [torrent] = await client.list_torrents()
    assert torrent.trackers_known is False


@pytest.mark.parametrize("version", ["5.1.4", "5.2.3", "5.3.1"])
async def test_newer_clients_list_trackers_in_one_request(version):
    """Q-07: includeTrackers replaces one /torrents/trackers call per torrent."""
    fake, client = await connected(version)
    fake.add(H)
    [torrent] = await client.list_torrents()
    paths = [c[1] for c in fake.calls]
    assert not any("torrents/trackers" in p for p in paths)
    assert torrent.trackers_known


async def test_a_non_json_answer_is_a_client_error():
    import httpx

    _fake, client = await connected("5.2.3")

    def html(_request):
        return httpx.Response(200, text="<html>proxy page</html>")

    client._client = httpx.AsyncClient(base_url="http://qbit:8080/api/v2", transport=httpx.MockTransport(html))
    with pytest.raises(ClientError):
        await client.list_torrents()


# --- Q-04: replace_torrent against asynchronous removal -------------------------


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    from stallarr.recovery import actions

    async def instant(_seconds):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", instant)


async def _replace(version, *, removal_lag=0, fail_add=False, limits=None):
    from stallarr.recovery import actions
    from stallarr.trackers.base import Capability

    data, infohash = torrent_bytes("replace")
    fake, client = await connected(version, removal_lag=removal_lag)
    fake.add(infohash, **(limits or {}))
    fake.exports[infohash] = data

    class Plugin:
        def can(self, cap):
            return cap is Capability.TORRENT_FILE

        async def fetch_torrent_file(self, _h, **_kw):
            return data

    torrent = await client.get_torrent(infohash)
    assert torrent is not None
    if fail_add:
        # Only the first re-add fails; the backup re-add must succeed.
        original = client.add_torrent_file
        calls = {"n": 0}

        async def flaky(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ClientError("refused")
            return await original(*a, **k)

        client.add_torrent_file = flaky
    result = await actions.replace_torrent(client, torrent, Plugin())
    return fake, client, infohash, result


@pytest.mark.parametrize("version", VERSIONS)
async def test_replace_waits_for_the_async_removal(version):
    fake, _client, infohash, result = await _replace(version, removal_lag=3)
    assert result.ok, result.message
    assert infohash in fake.torrents


@pytest.mark.parametrize("version", VERSIONS)
async def test_replace_failure_restores_the_exported_copy(version):
    fake, _client, infohash, result = await _replace(version, fail_add=True)
    assert not result.ok
    assert "original was re-added" in result.message
    assert infohash in fake.torrents


async def test_replace_carries_share_limits_over():
    fake, _client, infohash, result = await _replace(
        "5.3.1", limits={"ratio_limit": 3.0, "seeding_time_limit": 600}
    )
    assert result.ok
    assert fake.torrents[infohash]["ratio_limit"] == 3.0
    assert fake.torrents[infohash]["seeding_time_limit"] == 600


async def test_replace_gives_up_cleanly_when_removal_never_finishes():
    from stallarr.recovery import actions

    actions._REPLACE_POLL_SECONDS = 3.0
    try:
        fake, _client, _infohash, result = await _replace("5.2.3", removal_lag=10_000)
    finally:
        actions._REPLACE_POLL_SECONDS = 30.0
    assert not result.ok
    assert "did not finish removing" in result.message
    assert fake.called("/torrents/add") == []
