"""A fake qBittorrent WebUI that enforces what each release really requires.

K-02. `FakeClient` in test_engine.py records method names and accepts anything,
so a request the real server rejects used to pass. This fake answers HTTP 400
when a required form field is missing, and models the answer formats that
changed between releases. It is built from the qBittorrent source at each
release tag (see section 5.1 of the Dec 2026 review):

=============================  ===============  ======================  ===================
                               4.6.7 / 5.1.4    5.2.3                   5.3.1
=============================  ===============  ======================  ===================
editTracker required names     hash origUrl     hash url + (newUrl|     as 5.2.3
                               newUrl           tier)
setShareLimits required names  hashes ratioLimit as left plus           as 5.2.3 plus
                               seedingTimeLimit shareLimitAction        shareLimitsMode
                               inactiveSeeding
                               TimeLimit
torrents/add answer            200 Ok./Fails.   JSON counts, 409 when   as 5.2.3
                                                nothing was added
extra torrents/info fields     5.1.4 only:      plus share_limit_action plus
                               comment,                                 share_limits_mode
                               reannounce,
                               private
includeTrackers                5.1.4 only       yes                     yes
stop/start verbs               pause/resume     stop/start              stop/start
                               (4.6.7)
                               stop/start
                               (5.1.4)
=============================  ===============  ======================  ===================

Add a version when qBittorrent releases one. Confirm any detail not in the
table against the upstream source before encoding it here.
"""

from __future__ import annotations

import email
import email.policy
import time
from typing import Any
from urllib.parse import parse_qs

import httpx

from stallarr.clients.qbittorrent import QbittorrentClient
from stallarr.config import QbitConfig
from stallarr.utils import infohash_from_torrent

VERSIONS = ("4.6.7", "5.1.4", "5.2.3", "5.3.1")


def _vt(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def _bytes_to_form(content: bytes) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(content.decode("utf-8"), keep_blank_values=True).items()}


class FakeQbit:
    """State plus a request handler. Use `.client()` to get a wired client."""

    def __init__(
        self,
        version: str = "5.2.3",
        *,
        username: str = "u",
        password: str = "p",
        removal_lag: int = 0,
    ) -> None:
        assert version in VERSIONS, version
        self.version = version
        self.v = _vt(version)
        self.username = username
        self.password = password
        self.torrents: dict[str, dict[str, Any]] = {}
        self.trackers: dict[str, list[dict[str, Any]]] = {}
        self.exports: dict[str, bytes] = {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        #: Number of `torrents/info` reads a deleted torrent stays visible for,
        #: which models qBittorrent's asynchronous removal (Q-04).
        self.removal_lag = removal_lag
        self._dying: dict[str, int] = {}
        self.fail_trackers_for: set[str] = set()
        self.fail_next_add = False
        self.cookie_valid = False
        self.free_space = 500 * 1024**3

    # --- helpers --------------------------------------------------------------

    @property
    def new_verbs(self) -> bool:
        return self.v >= (5, 0, 0)

    def client(self) -> QbittorrentClient:
        client = QbittorrentClient(
            QbitConfig(url="http://qbit:8080", username=self.username, password=self.password)
        )
        client._client = httpx.AsyncClient(
            base_url="http://qbit:8080/api/v2", transport=httpx.MockTransport(self.handle)
        )
        return client

    def add(self, infohash: str, **fields: Any) -> dict[str, Any]:
        raw = {
            "hash": infohash,
            "name": f"Release.{infohash[:6]}",
            "state": "uploading",
            "progress": 1.0,
            "size": 1024**3,
            "amount_left": 0,
            "downloaded": 1024**3,
            "uploaded": 1024**3,
            "ratio": 1.0,
            "num_seeds": 3,
            "num_leechs": 1,
            "dlspeed": 0,
            "upspeed": 100,
            "added_on": int(time.time()) - 86400,
            "completion_on": int(time.time()) - 80000,
            "last_activity": int(time.time()) - 10,
            "time_active": 80000,
            "seeding_time": 80000,
            "ratio_limit": -2,
            "seeding_time_limit": -2,
            "inactive_seeding_time_limit": -2,
            "category": "",
            "tags": "",
            "save_path": "/downloads",
            "eta": 8640000,
            "availability": 1.0,
        }
        if self.v >= (5, 1, 0):
            raw.update({"comment": "", "reannounce": 0, "private": True})
        if self.v >= (5, 2, 0):
            raw["share_limit_action"] = "Default"
        if self.v >= (5, 3, 0):
            raw["share_limits_mode"] = "Default"
        raw.update(fields)
        self.torrents[infohash] = raw
        self.trackers.setdefault(
            infohash,
            [{"url": "https://tracker.example/announce/KEY", "status": 2, "msg": "", "num_peers": 4,
              "num_seeds": 3, "num_leeches": 1}],
        )
        return raw

    def called(self, path: str) -> list[dict[str, Any]]:
        return [p for _m, route, p in self.calls if route == path]

    def _bad(self, text: str = "Missing required parameters") -> httpx.Response:
        return httpx.Response(400, text=text)

    # --- the handler ----------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v2")
        content_type = request.headers.get("content-type", "")
        if request.method == "POST" and content_type.startswith("application/x-www-form-urlencoded"):
            params: dict[str, Any] = _bytes_to_form(request.content)
        else:
            params = dict(request.url.params)
        self.calls.append((request.method, path, params))

        if path == "/auth/login":
            return self._login(params)
        if path != "/app/version" and not self.cookie_valid and (self.username or self.password):
            return httpx.Response(403, text="Forbidden")
        if path == "/app/version":
            return httpx.Response(200, text=f"v{self.version}")

        if path == "/torrents/info":
            return self._info(params)
        if path == "/torrents/trackers":
            h = params.get("hash", "")
            if h in self.fail_trackers_for:
                return httpx.Response(500, text="boom")
            if h not in self.trackers:
                return httpx.Response(404, text="Not Found")
            return httpx.Response(200, json=self.trackers[h])
        if path in ("/torrents/stop", "/torrents/pause", "/torrents/start", "/torrents/resume"):
            return self._stop_start(path, params)
        if path == "/torrents/reannounce" or path == "/torrents/recheck":
            return httpx.Response(200, text="")
        if path == "/torrents/editTracker":
            return self._edit_tracker(params)
        if path == "/torrents/setShareLimits":
            return self._set_share_limits(params)
        if path == "/torrents/addTrackers":
            if "hash" not in params or "urls" not in params:
                return self._bad()
            for url in params["urls"].split("\n"):
                self.trackers.setdefault(params["hash"], []).append(
                    {"url": url, "status": 1, "msg": "", "num_peers": 0, "num_seeds": -1, "num_leeches": -1}
                )
            return httpx.Response(200, text="")
        if path == "/torrents/removeTrackers":
            if "hash" not in params or "urls" not in params:
                return self._bad()
            gone = set(params["urls"].split("|"))
            self.trackers[params["hash"]] = [t for t in self.trackers[params["hash"]] if t["url"] not in gone]
            return httpx.Response(200, text="")
        if path in ("/torrents/addTags", "/torrents/removeTags"):
            if "hashes" not in params or "tags" not in params:
                return self._bad()
            for h in params["hashes"].split("|"):
                tags = {t for t in self.torrents[h]["tags"].split(", ") if t}
                for tag in params["tags"].split(","):
                    (tags.add if path.endswith("addTags") else tags.discard)(tag)
                self.torrents[h]["tags"] = ", ".join(sorted(tags))
            return httpx.Response(200, text="")
        if path == "/torrents/add":
            return self._add(request, content_type)
        if path == "/torrents/delete":
            if "hashes" not in params or "deleteFiles" not in params:
                return self._bad()
            for h in params["hashes"].split("|"):
                if h in self.torrents:
                    self._dying[h] = self.removal_lag
            return httpx.Response(200, text="")
        if path == "/torrents/export":
            data = self.exports.get(params.get("hash", ""))
            return httpx.Response(200, content=data) if data else httpx.Response(404, text="Not Found")
        if path == "/sync/maindata":
            return httpx.Response(200, json={"server_state": {"free_space_on_disk": self.free_space}})
        if path == "/transfer/info":
            return httpx.Response(200, json={"connection_status": "connected"})
        return httpx.Response(404, text="Not Found")

    # --- routes ---------------------------------------------------------------

    def _login(self, params: dict[str, Any]) -> httpx.Response:
        ok = params.get("username") == self.username and params.get("password") == self.password
        if not ok:
            return httpx.Response(401, text="Fails.") if self.v >= (5, 2, 0) else httpx.Response(200, text="Fails.")
        self.cookie_valid = True
        headers = {"set-cookie": "QBT_SID_8080=abc123; path=/"}
        if self.v >= (5, 2, 0):
            return httpx.Response(200, text="", headers=headers)
        return httpx.Response(200, text="Ok.", headers=headers)

    def _info(self, params: dict[str, Any]) -> httpx.Response:
        wanted = set(params["hashes"].split("|")) if params.get("hashes") else None
        out = []
        for h, raw in list(self.torrents.items()):
            if h in self._dying:
                if self._dying[h] <= 0:
                    del self.torrents[h]
                    del self._dying[h]
                    continue
                self._dying[h] -= 1
            if wanted is not None and h not in wanted:
                continue
            row = dict(raw)
            if self.v >= (5, 1, 0) and str(params.get("includeTrackers", "")).lower() == "true":
                row["trackers"] = self.trackers.get(h, [])
            out.append(row)
        return httpx.Response(200, json=out)

    def _stop_start(self, path: str, params: dict[str, Any]) -> httpx.Response:
        verb = path.rsplit("/", 1)[1]
        legacy = verb in ("pause", "resume")
        if legacy == self.new_verbs:
            return httpx.Response(404, text="Not Found")
        if "hashes" not in params:
            return self._bad()
        stopping = verb in ("stop", "pause")
        for h in params["hashes"].split("|"):
            if h in self.torrents:
                self.torrents[h]["state"] = "stoppedUP" if stopping else "uploading"
        return httpx.Response(200, text="")

    def _edit_tracker(self, params: dict[str, Any]) -> httpx.Response:
        if self.v >= (5, 2, 0):
            if "hash" not in params or "url" not in params or ("newUrl" not in params and "tier" not in params):
                return self._bad()
            old = params["url"]
        else:
            if "hash" not in params or "origUrl" not in params or "newUrl" not in params:
                return self._bad()
            old = params["origUrl"]
        entries = self.trackers.get(params["hash"], [])
        match = [t for t in entries if t["url"] == old]
        if not match:
            return httpx.Response(409, text="Conflict")
        if "newUrl" in params:
            match[0]["url"] = params["newUrl"]
        return httpx.Response(200, text="")

    def _set_share_limits(self, params: dict[str, Any]) -> httpx.Response:
        required = ["hashes", "ratioLimit", "seedingTimeLimit", "inactiveSeedingTimeLimit"]
        if self.v >= (5, 2, 0):
            required.append("shareLimitAction")
        if self.v >= (5, 3, 0):
            required.append("shareLimitsMode")
        if any(name not in params for name in required):
            return self._bad()
        for h in params["hashes"].split("|"):
            raw = self.torrents.get(h)
            if raw is None:
                continue
            raw["ratio_limit"] = float(params["ratioLimit"])
            raw["seeding_time_limit"] = int(params["seedingTimeLimit"])
            raw["inactive_seeding_time_limit"] = int(params["inactiveSeedingTimeLimit"])
            if "shareLimitAction" in params:
                raw["share_limit_action"] = params["shareLimitAction"]
            if "shareLimitsMode" in params:
                raw["share_limits_mode"] = params["shareLimitsMode"]
        return httpx.Response(200, text="")

    def _add(self, request: httpx.Request, content_type: str) -> httpx.Response:
        message = email.message_from_bytes(
            b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + request.content,
            policy=email.policy.HTTP,
        )
        form: dict[str, Any] = {}
        data = b""
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "torrents":
                data = part.get_payload(decode=True)
            else:
                form[name] = part.get_content()
        self.calls[-1][2].update(form)
        infohash = infohash_from_torrent(data) if data else None
        failed = (
            self.fail_next_add
            or not infohash
            or (infohash in self.torrents and infohash not in self._dying)
            or (infohash in self._dying)
        )
        self.fail_next_add = False
        if failed:
            if self.v >= (5, 2, 0):
                return httpx.Response(
                    409,
                    json={"success_count": 0, "failure_count": 1, "pending_count": 0, "added_torrent_ids": []},
                )
            return httpx.Response(200, text="Fails.")
        assert infohash
        stopped = str(form.get("stopped", form.get("paused", "false"))).lower() == "true"
        raw = self.add(
            infohash,
            category=form.get("category", ""),
            tags=form.get("tags", ""),
            save_path=form.get("savepath", "/downloads"),
            state="stoppedUP" if stopped else "checkingUP",
        )
        for field, key in (
            ("ratioLimit", "ratio_limit"),
            ("seedingTimeLimit", "seeding_time_limit"),
            ("inactiveSeedingTimeLimit", "inactive_seeding_time_limit"),
        ):
            if field in form:
                raw[key] = float(form[field]) if field == "ratioLimit" else int(form[field])
        if self.v >= (5, 2, 0):
            return httpx.Response(
                200,
                json={"success_count": 1, "failure_count": 0, "pending_count": 0, "added_torrent_ids": [infohash]},
            )
        return httpx.Response(200, text="Ok.")
