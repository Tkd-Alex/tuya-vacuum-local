"""Coordinator: local push connection + Tuya Cloud map fetching."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import queue
import socket
import threading
from concurrent.futures import Future, ThreadPoolExecutor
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
    CONF_DEVICE_KEY, CONF_DEVICE_VERSION, CONF_P2P_PASSWORD, CONF_REGION, DOMAIN, DP_COMMAND,
    DP_STATUS, MAP_REFRESH_CLEANING, MAP_REFRESH_IDLE, REGIONS,
    STATUS_CLEANING, STATUS_DOCKED, STATUS_PAUSED, STATUS_RETURNING,
    CONF_STANDARD_PROTOCOL, DP_MODE, DP_SUCTION, DP_WATER, SUCTION_OPTIONS, WATER_OPTIONS,
)
from .map_decoder import VacuumMap, last_valid_point, parse_map, parse_path_file, render
from .p2p import CMD_LAN_302, P2PSession, auth_hash

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
P2P_USER_ID = "tuya_vacuum_local"  # the robot does not check the user id

# Signalling frames carry the bare encrypted JSON (no "3.3" version header).
if CMD_LAN_302 not in tinytuya.NO_PROTOCOL_HEADER_CMDS:
    tinytuya.NO_PROTOCOL_HEADER_CMDS.append(CMD_LAN_302)


class LocalLink(threading.Thread):
    """Persistent local connection that streams DP updates (push)."""

    def __init__(self, cfg: dict, on_dps, on_reconfigured=None, cloud_key=None) -> None:
        super().__init__(name=f"tuya_vacuum_{cfg[CONF_DEVICE_ID][-6:]}", daemon=True)
        self._cfg = dict(cfg)
        self._on_dps = on_dps
        self._on_reconfigured = on_reconfigured
        self._cloud_key = cloud_key
        self._last_discovery = 0.0
        self._stop = threading.Event()
        self._queue: queue.Queue[tuple[str, Any, Future]] = queue.Queue()
        self.connected = False
        self.on_signal = None  # P2P signalling messages (cmd 0x20) from the robot

    def _device(self) -> tinytuya.Device:
        d = tinytuya.Device(
            self._cfg[CONF_DEVICE_ID], self._cfg[CONF_DEVICE_IP], self._cfg[CONF_DEVICE_KEY],
            version=float(self._cfg.get(CONF_DEVICE_VERSION, 3.3)),
        )
        d.set_socketTimeout(5)
        return d

    def stop(self) -> None:
        self._stop.set()

    # ── recovery: new IP (DHCP) or new local key (re-pairing) ─────

    def _probe(self, ip: str, key: str) -> bool:
        d = tinytuya.Device(self._cfg[CONF_DEVICE_ID], ip, key,
                            version=float(self._cfg.get(CONF_DEVICE_VERSION, 3.3)))
        d.set_socketTimeout(3)
        try:
            st = d.status()
            return bool(st and "dps" in st)
        except Exception:  # noqa: BLE001
            return False
        finally:
            d.close()

    def _scan_subnet(self, key: str) -> str | None:
        """Find hosts with TCP 6668 open in the old IP's /24, then verify with the key."""
        base = ".".join(self._cfg[CONF_DEVICE_IP].split(".")[:3])
        open_hosts: list[str] = []

        def check(i: int) -> None:
            ip = f"{base}.{i}"
            try:
                with socket.create_connection((ip, 6668), timeout=0.5):
                    open_hosts.append(ip)
            except OSError:
                pass

        with ThreadPoolExecutor(max_workers=64) as pool:
            list(pool.map(check, range(1, 255)))
        for ip in open_hosts:
            if self._probe(ip, key):
                return ip
        return None

    def _recover(self) -> None:
        if time.monotonic() - self._last_discovery < 600:
            return
        self._last_discovery = time.monotonic()
        ip, key = self._cfg[CONF_DEVICE_IP], self._cfg[CONF_DEVICE_KEY]
        if self._cloud_key:
            try:
                new_key = self._cloud_key()
                if new_key and new_key != key:
                    _LOGGER.warning("Local key changed in Tuya Cloud, updating")
                    key = new_key
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Cloud key lookup failed: %s", err)
        if not self._probe(ip, key):
            try:
                with socket.create_connection((ip, 6668), timeout=2):
                    port_open = True
            except OSError:
                port_open = False
            if port_open and key == self._cfg[CONF_DEVICE_KEY]:
                # Same IP answers on 6668: the robot is there but refuses us —
                # almost always the 2-session limit (Tuya app, tuya-local, …).
                _LOGGER.warning(
                    "Robot at %s refuses the local session: it accepts only 2 local "
                    "connections. Close other local clients (tuya-local, LocalTuya, scripts).", ip)
                return
            _LOGGER.warning("Robot not reachable at %s, searching the LAN", ip)
            found = tinytuya.find_device(self._cfg[CONF_DEVICE_ID]).get("ip")
            if not (found and self._probe(found, key)):
                found = self._scan_subnet(key)
            if not found:
                _LOGGER.warning("Robot not found on the LAN")
                return
            ip = found
        if (ip, key) != (self._cfg[CONF_DEVICE_IP], self._cfg[CONF_DEVICE_KEY]):
            _LOGGER.warning("Robot reachable again at %s", ip)
            self._cfg[CONF_DEVICE_IP], self._cfg[CONF_DEVICE_KEY] = ip, key
            if self._on_reconfigured:
                self._on_reconfigured(ip, key)

    def run(self) -> None:
        backoff = 2
        failures = 0
        while not self._stop.is_set():
            dev = self._device()
            dev.set_socketPersistent(True)
            try:
                status = dev.status()
                if not status or "dps" not in status:
                    raise ConnectionError(f"bad status {status}")
                self.connected = True
                backoff = 2
                failures = 0
                self._on_dps(status["dps"], full=True)
                # Silent state query (what the app sends when opened): the robot
                # answers with its status snapshot incl. restricted zones (0x39).
                # Only while docked — 0x4C also means "resume" when paused.
                if status["dps"].get(DP_STATUS) in STATUS_DOCKED:
                    dev.set_value(DP_COMMAND, protocol.b64(protocol.frame(protocol.CMD_RESUME)), nowait=True)
                dev.set_socketTimeout(1)
                last_hb = time.monotonic()
                while not self._stop.is_set():
                    self._drain(dev)
                    msg = dev.receive()
                    if msg and "header" in msg:
                        # P2P signalling (cmd 0x20); tinytuya also merges its dps cache in.
                        if self.on_signal:
                            self.on_signal(msg)
                    elif msg and "dps" in msg:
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
                failures += 1
                if failures >= 3:
                    try:
                        self._recover()
                    except Exception as rec_err:  # noqa: BLE001
                        _LOGGER.debug("Recovery failed: %s", rec_err)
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
                kind, data, fut = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "signal":
                    raw = json.dumps(data, separators=(",", ":")).encode()
                    dev._send_receive(tinytuya.MessagePayload(CMD_LAN_302, raw), getresponse=False)
                else:
                    dev.set_multiple_values({str(k): v for k, v in data.items()}, nowait=True)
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
        self._queue.put(("dps", dps, fut))
        fut.result(timeout=timeout)

    def send_signal(self, msg: dict) -> None:
        """Queue a P2P signalling message (cmd 0x20) on the local session."""
        if not self.connected:
            raise ConnectionError("Robot not connected")
        self._queue.put(("signal", msg, Future()))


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
        self.no_go_zones: list[dict] = []
        self.path_time: float | None = None  # end of the run whose path is drawn
        self.cleaning_mode: str = "auto"
        self.robot_position: tuple[int, int] | None = None
        self._store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._token: tuple[str, float] | None = None
        self._link = LocalLink(self.cfg, self._on_dps_thread, self._on_reconfigured_thread,
                               self._cloud_local_key if self.has_cloud else None)
        self._unsubs: list = []
        self._prev_status: str | None = None
        self._map_lock = threading.Lock()
        self.room_listeners: list = []
        self._skip_reload = False
        # Live map over Tuya P2P (optional, needs the device's P2P password)
        self._p2p: P2PSession | None = None
        self._live_files: dict[str, bytes] = {}
        self._live_lock = threading.Lock()
        self._live_busy = False
        self.live_active = False
        self._link.on_signal = self._on_signal_thread

    # ── lifecycle ────────────────────────────────────────────────

    @property
    def has_cloud(self) -> bool:
        return bool(self.cfg.get(CONF_CLIENT_ID) and self.cfg.get(CONF_CLIENT_SECRET))

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.rooms = {int(k): v for k, v in stored.get("rooms", {}).items()}
        self.no_go_zones = stored.get("no_go_zones", [])
        self._link.start()
        if self.has_cloud:
            self._unsubs.append(async_track_time_interval(
                self.hass, self._async_periodic_map, timedelta(seconds=MAP_REFRESH_CLEANING)))
            self.hass.async_create_task(self.async_refresh_map())

    async def async_stop(self) -> None:
        self._stop_live()
        self._link.stop()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def _async_update_data(self) -> dict[str, Any]:
        return self.dps

    # ── local push ───────────────────────────────────────────────

    def _cloud_local_key(self) -> str | None:
        return (self._cloud_get(f"/v1.0/devices/{self.device_id}").get("result") or {}).get("local_key")

    def _on_reconfigured_thread(self, ip: str, key: str) -> None:
        def _update() -> None:
            entry = self.config_entry
            self.cfg[CONF_DEVICE_IP], self.cfg[CONF_DEVICE_KEY] = ip, key
            data = {**entry.data, CONF_DEVICE_IP: ip, CONF_DEVICE_KEY: key}
            options = {**entry.options}
            if CONF_DEVICE_IP in options:
                options[CONF_DEVICE_IP] = ip
            self._skip_reload = True
            self.hass.config_entries.async_update_entry(entry, data=data, options=options)
        self.hass.loop.call_soon_threadsafe(_update)

    def _on_dps_thread(self, dps: dict, full: bool = False, offline: bool = False) -> None:
        self.hass.loop.call_soon_threadsafe(self._on_dps, dps, full, offline)

    @callback
    def _on_dps(self, dps: dict, full: bool, offline: bool) -> None:
        if offline:
            self._stop_live()
            if self.available:
                self.available = False
                self.async_set_updated_data(self.dps)
            return
        self.available = True
        # A status reply after (re)connecting doesn't carry every DP (e.g. clean
        # area/time): merge it so those keep their last value instead of going unknown.
        self.dps.update(dps)
        raw = dps.get(DP_COMMAND)
        if raw:
            try:
                for cmd, payload in protocol.iter_frames(base64.b64decode(raw)):
                    if cmd == protocol.CMD_ROOM_CLEAN_REPORT:
                        self.last_selection = protocol.parse_room_selection(payload)
                    elif cmd == protocol.CMD_NOGO_REPORT:
                        zones = protocol.parse_nogo_zones(payload)
                        zones = [{"type": z["type"], "points": [list(p) for p in z["points"]]} for z in zones]
                        if zones != self.no_go_zones:
                            self.no_go_zones = zones
                            self.hass.async_create_task(self._async_zones_changed())
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Unparsable DP15 %s", raw)
        status = self.dps.get(DP_STATUS)
        if status != self._prev_status:
            self._on_status_change(self._prev_status, status)
            self._prev_status = status
        self._update_live()
        self.async_set_updated_data(self.dps)

    @callback
    def _on_status_change(self, old: str | None, new: str | None) -> None:
        if not self.has_cloud or old is None:
            return
        if new in STATUS_CLEANING and old not in STATUS_CLEANING and self.vmap and self.vmap.path:
            # A new run started: the stored path belongs to the previous one.
            self.vmap.path = []
            self.path_time = None
            self.hass.async_create_task(self._async_rerender())
        if old in STATUS_CLEANING | {"goto_charge"} and new in STATUS_DOCKED:
            # Cloud publishes the final map ~1-2 min after docking.
            for delay in (30, 120, 300):
                async_call_later(self.hass, delay, self._async_delayed_map)

    # ── live map (Tuya P2P) ──────────────────────────────────────

    @property
    def has_live(self) -> bool:
        return bool(self.cfg.get(CONF_P2P_PASSWORD))

    @callback
    def _update_live(self) -> None:
        want = (self.has_live and self.available
                and self.status in STATUS_CLEANING | STATUS_RETURNING | STATUS_PAUSED)
        if want and self._p2p is None:
            _LOGGER.debug("Starting live map session")
            self._p2p = P2PSession(
                self.device_id, self.cfg[CONF_DEVICE_IP], P2P_USER_ID,
                auth_hash(self.cfg[CONF_P2P_PASSWORD].strip(), self.cfg[CONF_DEVICE_KEY]),
                self._link.send_signal, self._on_live_file_thread)
            self._p2p.start()
        elif not want and self._p2p is not None:
            self._stop_live()

    @callback
    def _stop_live(self) -> None:
        if self._p2p is not None:
            _LOGGER.debug("Stopping live map session")
            self._p2p.stop()
            self._p2p = None
        with self._live_lock:
            self._live_files.clear()
        self.live_active = False

    def _on_signal_thread(self, msg: dict) -> None:
        p2p = self._p2p
        if p2p is not None:
            p2p.signal_in(msg)

    def _on_live_file_thread(self, name: str, data: bytes) -> None:
        with self._live_lock:
            self._live_files[name.removesuffix(".stream")] = data  # X6 sends names without it
        # cleanPath is the last file of each ~3 s round: render once per round.
        if name.startswith("cleanPath"):
            self.hass.loop.call_soon_threadsafe(self._schedule_live_render)

    @callback
    def _schedule_live_render(self) -> None:
        if self._p2p is None or self._live_busy:
            return
        self._live_busy = True
        self.hass.async_create_task(self._async_live_render())

    def _live_render_job(self):
        with self._live_lock:
            layout = self._live_files.get("map.bin")
            path = self._live_files.get("cleanPath.bin")
        if not layout:
            return None
        vmap = parse_map(layout)
        vmap.path = parse_path_file(path) if path else []
        robot = last_valid_point(vmap) or self.robot_position
        self._log_live_round(vmap, layout, path, robot)
        png, meta = render(vmap, robot=robot, no_go=self.no_go_zones)
        return vmap, robot, png, meta

    def _log_live_round(self, vmap, layout: bytes, path: bytes | None, robot) -> None:
        """Diagnostics for the live map: the frame of each round, and a warning
        when it changes or the robot lands off the floor (map drawn shifted)."""
        frame = (vmap.width, vmap.height, vmap.origin_x, vmap.origin_y, vmap.resolution, vmap.charger)
        cell = None
        if robot:
            c, r = vmap.to_cell(*robot)
            if 0 <= int(c) < vmap.width and 0 <= int(r) < vmap.height:
                cell = vmap.grid[int(r) * vmap.width + int(c)]
        _LOGGER.debug(
            "Live round: frame(w,h,ox,oy,res,chg)=%s map_hdr=%s path_hdr=%s pts=%d first=%s last=%s robot=%s cell=%s",
            frame, layout[:24].hex(" "), path[:16].hex(" ") if path else None, len(vmap.path),
            vmap.path[0] if vmap.path else None, vmap.path[-1] if vmap.path else None,
            robot, None if cell is None else f"0x{cell:02x}")
        prev = getattr(self, "_live_frame", None)
        if prev is not None and prev != frame:
            _LOGGER.warning("Live map frame changed: %s -> %s (map_hdr %s)", prev, frame, layout[:24].hex(" "))
        self._live_frame = frame
        off = robot is not None and (cell is None or cell == 0xFF)  # 0xFF: unknown cell
        if off and not getattr(self, "_live_off_warned", False):
            _LOGGER.warning("Live robot position %s is off the map floor (frame %s, path_hdr %s, last pts %s)",
                            robot, frame, path[:16].hex(" ") if path else None, vmap.path[-5:])
        self._live_off_warned = off

    async def _async_live_render(self) -> None:
        try:
            result = await self.hass.async_add_executor_job(self._live_render_job)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Live map render failed: %s", err)
            result = None
        finally:
            self._live_busy = False
        if result is None or self._p2p is None:
            return
        self.vmap, self.robot_position, self.map_image, self.map_meta = result
        self.live_active = True
        self.path_time = self.map_updated = time.time()
        self.async_set_updated_data(self.dps)

    async def _async_rerender(self) -> None:
        if not self.vmap:
            return
        vmap = self.vmap
        png, meta = await self.hass.async_add_executor_job(
            lambda: render(vmap, robot=self.robot_position, no_go=self.no_go_zones))
        self.map_image, self.map_meta = png, meta
        self.map_updated = time.time()
        self.async_set_updated_data(self.dps)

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

    @property
    def standard_protocol(self) -> bool:
        return bool(self.cfg.get(CONF_STANDARD_PROTOCOL))

    async def async_clean_rooms(self, jobs, set_suction: bool = False, set_water: bool = False) -> None:
        """Start a room cleaning with the frame the model understands."""
        if not self.standard_protocol:
            await self.async_send_frame(protocol.build_room_clean(jobs))
            return
        # The 0x14 frame has no per-room suction/water: use the global DPs.
        dps = {}
        if set_suction:
            dps[DP_SUCTION] = SUCTION_OPTIONS[max(1, min(4, jobs[0].suction)) - 1]
        if set_water:
            dps[DP_WATER] = WATER_OPTIONS[max(0, min(3, jobs[0].water))]
        if dps:
            await self.async_send(dps)
        await self.async_send_frame(protocol.build_room_clean_std(
            [j.room_id for j in jobs], max(j.passes for j in jobs)))
        await asyncio.sleep(1.5)
        await self.async_send({DP_MODE: "select_room"})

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
            run_time = time.time()
        else:
            lst = self._cloud_get(f"/v1.0/users/sweepers/file/{did}/list?file_type=pic&page_no=1&page_size=1")
            datas = (lst.get("result") or {}).get("datas") or []
            if not datas:
                return False
            file_id = str(datas[0]["id"])
            run_time = datas[0].get("time")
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
        png, meta = render(vmap, robot=self.robot_position, no_go=self.no_go_zones)
        self.vmap, self.map_image, self.map_meta = vmap, png, meta
        self.map_file_id = file_id
        self.path_time = run_time if vmap.path else None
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
            await self._async_save()
            for listener in list(self.room_listeners):
                listener()
        self.async_set_updated_data(self.dps)

    async def _async_save(self) -> None:
        await self._store.async_save({
            "rooms": {str(k): v for k, v in self.rooms.items()},
            "no_go_zones": self.no_go_zones,
        })

    async def _async_zones_changed(self) -> None:
        _LOGGER.info("Restricted zones updated: %d zone(s)", len(self.no_go_zones))
        await self._async_save()
        await self._async_rerender()

    async def _async_periodic_map(self, _now) -> None:
        if self.live_active:
            return  # the live session is fresher than the cloud
        if self.is_cleaning or time.time() - self.map_updated > MAP_REFRESH_IDLE:
            await self.async_refresh_map()
