"""Coordinator: local push connection + Tuya Cloud map fetching."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import queue
import threading
from concurrent.futures import Future
import time
from datetime import timedelta
from typing import Any

import requests
import tinytuya

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import protocol
from .const import (
    CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_DEVICE_ID, CONF_DEVICE_IP,
    CONF_DEVICE_KEY, CONF_DEVICE_VERSION, CONF_REGION, DOMAIN, DP_COMMAND,
    DP_STATUS, MAP_REFRESH_CLEANING, MAP_REFRESH_IDLE, REGIONS,
    STATUS_CLEANING, STATUS_DOCKED,
)
from .map_decoder import VacuumMap, parse_map, parse_path_file, render

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1


class LocalLink(threading.Thread):
    """Persistent local connection that streams DP updates (push)."""

    def __init__(self, cfg: dict, on_dps) -> None:
        super().__init__(name=f"tuya_vacuum_{cfg[CONF_DEVICE_ID][-6:]}", daemon=True)
        self._cfg = cfg
        self._on_dps = on_dps
        self._stop = threading.Event()
        self._queue: queue.Queue[tuple[dict, Future]] = queue.Queue()
        self.connected = False

    def _device(self) -> tinytuya.Device:
        d = tinytuya.Device(
            self._cfg[CONF_DEVICE_ID], self._cfg[CONF_DEVICE_IP], self._cfg[CONF_DEVICE_KEY],
            version=float(self._cfg.get(CONF_DEVICE_VERSION, 3.3)),
        )
        d.set_socketTimeout(5)
        return d

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        backoff = 2
        while not self._stop.is_set():
            dev = self._device()
            dev.set_socketPersistent(True)
            try:
                status = dev.status()
                if not status or "dps" not in status:
                    raise ConnectionError(f"bad status {status}")
                self.connected = True
                backoff = 2
                self._on_dps(status["dps"], full=True)
                dev.set_socketTimeout(1)
                last_hb = time.monotonic()
                while not self._stop.is_set():
                    self._drain(dev)
                    msg = dev.receive()
                    if msg and "dps" in msg:
                        self._on_dps(msg["dps"])
                    elif msg and msg.get("Err") in ("901", "905"):
                        raise ConnectionError(msg)
                    if time.monotonic() - last_hb > 9:
                        dev.heartbeat(nowait=True)
                        last_hb = time.monotonic()
            except Exception as err:  # noqa: BLE001
                if self.connected:
                    _LOGGER.warning("Local connection lost: %s", err)
                self.connected = False
                self._on_dps({}, offline=True)
            finally:
                try:
                    dev.close()
                except Exception:  # noqa: BLE001
                    pass
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def _drain(self, dev: tinytuya.Device) -> None:
        while True:
            try:
                dps, fut = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                dev.set_multiple_values({str(k): v for k, v in dps.items()}, nowait=True)
                fut.set_result(True)
            except Exception as err:  # noqa: BLE001
                fut.set_exception(err)
                raise

    def send(self, dps: dict[str, Any], timeout: float = 10) -> None:
        """Queue DPs on the persistent connection (the robot allows only 2 local
        sessions; tuya-local may hold the other one)."""
        if not self.connected:
            raise ConnectionError("Robot not connected")
        fut: Future = Future()
        self._queue.put((dps, fut))
        fut.result(timeout=timeout)


class TuyaVacuumCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Holds DP state, rooms and the rendered map."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry)
        self.cfg = {**entry.data, **entry.options}
        self.device_id: str = self.cfg[CONF_DEVICE_ID]
        self.dps: dict[str, Any] = {}
        self.available = False
        self.vmap: VacuumMap | None = None
        self.map_image: bytes | None = None
        self.map_meta: dict = {}
        self.map_updated: float = 0
        self.map_file_id: str | None = None
        self.rooms: dict[int, dict] = {}
        self.last_selection: list[protocol.RoomJob] = []
        self.robot_position: tuple[int, int] | None = None
        self._store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._token: tuple[str, float] | None = None
        self._link = LocalLink(self.cfg, self._on_dps_thread)
        self._unsubs: list = []
        self._prev_status: str | None = None
        self._map_lock = threading.Lock()
        self.room_listeners: list = []

    # ── lifecycle ────────────────────────────────────────────────

    @property
    def has_cloud(self) -> bool:
        return bool(self.cfg.get(CONF_CLIENT_ID) and self.cfg.get(CONF_CLIENT_SECRET))

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.rooms = {int(k): v for k, v in stored.get("rooms", {}).items()}
        self._link.start()
        if self.has_cloud:
            self._unsubs.append(async_track_time_interval(
                self.hass, self._async_periodic_map, timedelta(seconds=MAP_REFRESH_CLEANING)))
            self.hass.async_create_task(self.async_refresh_map())

    async def async_stop(self) -> None:
        self._link.stop()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def _async_update_data(self) -> dict[str, Any]:
        return self.dps

    # ── local push ───────────────────────────────────────────────

    def _on_dps_thread(self, dps: dict, full: bool = False, offline: bool = False) -> None:
        self.hass.loop.call_soon_threadsafe(self._on_dps, dps, full, offline)

    @callback
    def _on_dps(self, dps: dict, full: bool, offline: bool) -> None:
        if offline:
            if self.available:
                self.available = False
                self.async_set_updated_data(self.dps)
            return
        self.available = True
        if full:
            self.dps = dict(dps)
        else:
            self.dps.update(dps)
        raw = dps.get(DP_COMMAND)
        if raw:
            try:
                for cmd, payload in protocol.iter_frames(base64.b64decode(raw)):
                    if cmd == protocol.CMD_ROOM_CLEAN_REPORT:
                        self.last_selection = protocol.parse_room_selection(payload)
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Unparsable DP15 %s", raw)
        status = self.dps.get(DP_STATUS)
        if status != self._prev_status:
            self._on_status_change(self._prev_status, status)
            self._prev_status = status
        self.async_set_updated_data(self.dps)

    @callback
    def _on_status_change(self, old: str | None, new: str | None) -> None:
        if not self.has_cloud or old is None:
            return
        if old in STATUS_CLEANING | {"goto_charge"} and new in STATUS_DOCKED:
            # Cloud publishes the final map ~1-2 min after docking.
            for delay in (30, 120, 300):
                async_call_later(self.hass, delay, self._async_delayed_map)

    async def _async_delayed_map(self, _now) -> None:
        await self.async_refresh_map(force=True)

    @property
    def status(self) -> str | None:
        return self.dps.get(DP_STATUS)

    @property
    def is_cleaning(self) -> bool:
        return self.status in STATUS_CLEANING

    # ── commands ─────────────────────────────────────────────────

    async def async_send(self, dps: dict[str, Any]) -> None:
        _LOGGER.debug("send %s", dps)
        try:
            await self.hass.async_add_executor_job(self._link.send, dps)
        except Exception as err:
            raise HomeAssistantError(f"Unable to send command to the vacuum: {err}") from err

    async def async_send_frame(self, frame: bytes) -> None:
        _LOGGER.debug("send DP15 %s", frame.hex(" "))
        await self.async_send({DP_COMMAND: protocol.b64(frame)})

    def room_defaults(self, room_id: int) -> protocol.RoomJob:
        r = self.rooms.get(room_id, {})
        return protocol.RoomJob(
            room_id=room_id,
            suction=r.get("suction", 2) or 2,
            water=r.get("water", 0),
            passes=r.get("passes", 1) or 1,
        )

    def resolve_room(self, ref: Any) -> int:
        """Accept a room id (int/str) or a room name (case-insensitive)."""
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            rid = int(ref)
            if not self.rooms or rid in self.rooms:
                return rid
        if isinstance(ref, str):
            key = ref.strip().casefold()
            for rid, r in self.rooms.items():
                if r.get("name", "").casefold() == key:
                    return rid
        raise ValueError(f"Unknown room '{ref}'. Known rooms: "
                         + ", ".join(f"{k}={v.get('name')}" for k, v in sorted(self.rooms.items())))

    # ── cloud ────────────────────────────────────────────────────

    def _sign(self, method: str, path: str, token: str = "") -> dict:
        cid, secret = self.cfg[CONF_CLIENT_ID], self.cfg[CONF_CLIENT_SECRET]
        ts = str(int(time.time() * 1000))
        s2s = "\n".join([method, hashlib.sha256(b"").hexdigest(), "", path])
        sign = hmac.new(secret.encode(), (cid + token + ts + s2s).encode(), hashlib.sha256).hexdigest().upper()
        return {"client_id": cid, "sign": sign, "t": ts, "sign_method": "HMAC-SHA256", "access_token": token}

    def _base(self) -> str:
        return REGIONS.get(self.cfg.get(CONF_REGION, "eu"), REGIONS["eu"])

    def _cloud_get(self, path: str) -> dict:
        if not self._token or time.time() > self._token[1] - 60:
            p = "/v1.0/token?grant_type=1"
            r = requests.get(self._base() + p, headers=self._sign("GET", p), timeout=10).json()
            if not r.get("success"):
                raise RuntimeError(f"Tuya token error: {r.get('msg')}")
            self._token = (r["result"]["access_token"], time.time() + r["result"]["expire_time"])
        r = requests.get(self._base() + path, headers=self._sign("GET", path, self._token[0]), timeout=15).json()
        if not r.get("success"):
            raise RuntimeError(f"Tuya API {path}: {r.get('msg')}")
        return r

    def _fetch_map(self, force: bool) -> bool:
        """Download + render the newest map. Returns True if something changed."""
        did = self.device_id
        layout = path = None
        file_id = None
        live = self._cloud_get(f"/v1.0/users/sweepers/file/{did}/realtime-map").get("result") or []
        for m in live:
            url = m.get("map_url")
            if not url:
                continue
            if m.get("map_type") == 0:
                layout = requests.get(url, timeout=30).content
            elif m.get("map_type") == 1:
                path = requests.get(url, timeout=30).content
        if layout:
            file_id = "live:" + hashlib.md5(layout + (path or b"")).hexdigest()
        else:
            lst = self._cloud_get(f"/v1.0/users/sweepers/file/{did}/list?file_type=pic&page_no=1&page_size=1")
            datas = (lst.get("result") or {}).get("datas") or []
            if not datas:
                return False
            file_id = str(datas[0]["id"])
            if file_id == self.map_file_id and not force:
                return False
            res = self._cloud_get(f"/v1.0/users/sweepers/file/{did}/download?id={file_id}").get("result") or {}
            if res.get("app_map"):
                layout = requests.get(res["app_map"], timeout=30).content
            if res.get("robot_map"):
                path = requests.get(res["robot_map"], timeout=30).content
        if not layout or (file_id == self.map_file_id and not force):
            return False
        vmap = parse_map(layout)
        if path:
            extra = parse_path_file(path)
            if extra:
                vmap.path = extra
        if self.is_cleaning and vmap.path:
            self.robot_position = vmap.path[-1]
        elif self.status in STATUS_DOCKED:
            self.robot_position = None
        png, meta = render(vmap, robot=self.robot_position)
        self.vmap, self.map_image, self.map_meta = vmap, png, meta
        self.map_file_id = file_id
        self.map_updated = time.time()
        return True

    async def async_refresh_map(self, force: bool = False) -> None:
        if not self.has_cloud:
            return

        def _run() -> bool:
            if not self._map_lock.acquire(blocking=False):
                return False
            try:
                return self._fetch_map(force)
            finally:
                self._map_lock.release()

        try:
            changed = await self.hass.async_add_executor_job(_run)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Map refresh failed: %s", err)
            return
        if not changed or not self.vmap:
            return
        new_rooms = {
            rid: {"name": r.name, "order": r.order, "passes": r.passes,
                  "suction": r.suction, "water": r.water}
            for rid, r in self.vmap.rooms.items()
        }
        if new_rooms and new_rooms != self.rooms:
            self.rooms = new_rooms
            await self._store.async_save({"rooms": {str(k): v for k, v in new_rooms.items()}})
            for listener in list(self.room_listeners):
                listener()
        self.async_set_updated_data(self.dps)

    async def _async_periodic_map(self, _now) -> None:
        if self.is_cleaning or time.time() - self.map_updated > MAP_REFRESH_IDLE:
            await self.async_refresh_map()
