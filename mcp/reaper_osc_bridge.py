import asyncio
import json
import os
import platform
import re
import time
from typing import Dict, Any, Optional

import websockets
from websockets.exceptions import ConnectionClosed
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient

MCP_URL = "ws://127.0.0.1:8765"
DEFAULT_PLUGIN = "VSTi: ReaSynth (Cockos)"

REAPER_TARGET_IP = "127.0.0.1"
REAPER_LISTEN_PORT = 8000   # bridge → REAPER IN
BRIDGE_LISTEN_PORT = 9000   # REAPER → bridge OUT

ACTION_PLAY_STOP = 40044
ACTION_PLAY_PAUSE = 40073
ACTION_STOP = 1016
ACTION_RECORD = 1013


def reaper_resource_dir() -> str:
    sysname = platform.system()
    if sysname == "Windows":
        base = os.path.join(os.environ.get("APPDATA", ""), "REAPER")
    elif sysname == "Darwin":
        base = os.path.expanduser("~/Library/Application Support/REAPER")
    else:
        base = os.path.expanduser("~/.config/REAPER")
    mcp = os.path.join(base, "mcp")
    os.makedirs(mcp, exist_ok=True)
    return mcp

MCP_DIR = reaper_resource_dir()
CTRL_FILE = os.path.join(MCP_DIR, "control.txt")
RES_FILE  = os.path.join(MCP_DIR, "result.txt")


class ReaperOSCBridge:
    def __init__(self):
        self.ws = None
        self.osc_out = SimpleUDPClient(REAPER_TARGET_IP, REAPER_LISTEN_PORT)
        self.subscribed_tracks = set()
        self.level_cache: Dict[int, Dict[str, float]] = {}

    async def connect_mcp(self):
        while True:
            try:
                self.ws = await websockets.connect(MCP_URL, ping_interval=20, ping_timeout=20)
                await self.ws.send(json.dumps({"hello": "bridge", "daw": "reaper"}))
                print("[bridge] connected to MCP")
                return
            except Exception as e:
                print("[bridge] MCP connect failed:", e)
                await asyncio.sleep(2)

    async def mcp_rx_loop(self):
        assert self.ws is not None
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                await self.dispatch_mcp(msg)
        except ConnectionClosed:
            print("[bridge] MCP disconnected")
            self.ws = None

    async def mcp_tx(self, obj: Dict[str, Any]):
        if self.ws is None:
            return
        try:
            await self.ws.send(json.dumps(obj))
        except Exception:
            pass

    def send_transport_action(self, action_id: int):
        self.osc_out.send_message("/action", action_id)

    def set_track_volume(self, track: int, value: float):
        self.osc_out.send_message(f"/track/{track}/volume", float(value))

    def set_track_pan(self, track: int, value: float):
        self.osc_out.send_message(f"/track/{track}/pan", float(value))

    def _write_control(self, payload: Dict[str, Any]) -> int:
        seq = int(time.time() * 1000)
        lines = [f"SEQ={seq}"]
        for k, v in payload.items():
            if isinstance(v, list) and k == "NOTES":
                for n in v:
                    lines.append(
                        f"NOTE={int(n.get('pitch',60))},{float(n.get('start_qn',0))},{float(n.get('end_qn',0.5))},{int(n.get('vel',100))},{int(n.get('chan',0))}"
                    )
            else:
                lines.append(f"{k.upper()}={v}")
        tmp = CTRL_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, CTRL_FILE)
        return seq

    def _read_result(self) -> Optional[Dict[str, str]]:
        if not os.path.exists(RES_FILE):
            return None
        try:
            data = {}
            with open(RES_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    data[k] = v
            return data
        except Exception:
            return None

    async def _await_result(self, seq: int, timeout: float = 5.0) -> Dict[str, Any]:
        t0 = time.time()
        while time.time() - t0 < timeout:
            res = self._read_result()
            if res and int(res.get("SEQ", 0)) == seq:
                return res
            await asyncio.sleep(0.05)
        return {"SEQ": str(seq), "STATUS": "timeout", "MESSAGE": "No response from ReaScript runner"}

    async def deep_call(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        seq = self._write_control(payload)
        timeout = 20.0 if payload.get("CMD") == "render_preview" else 5.0
        res = await self._await_result(seq, timeout=timeout)
        return res

    async def dispatch_mcp(self, msg: Dict[str, Any]):
        cat = msg.get("category")
        cmd = msg.get("cmd")
        if not cat or not cmd:
            return

        if cat == "transport":
            if cmd == "play":
                self.send_transport_action(ACTION_PLAY_STOP)
            elif cmd == "stop":
                self.send_transport_action(ACTION_STOP)
            elif cmd == "record":
                self.send_transport_action(ACTION_RECORD)
            elif cmd == "pause":
                self.send_transport_action(ACTION_PLAY_PAUSE)
            await self.mcp_tx({"source": "bridge", "status": "ok", "cmd": cmd})

        elif cat == "mixer":
            track = int(msg.get("track", 1))
            if cmd == "set_volume":
                val = float(msg.get("value", 0.8))
                self.set_track_volume(track, val)
                await self.mcp_tx({"source": "bridge", "status": "ok", "cmd": cmd, "track": track, "value": val})
            elif cmd == "set_pan":
                val = float(msg.get("value", 0.5))
                self.set_track_pan(track, val)
                await self.mcp_tx({"source": "bridge", "status": "ok", "cmd": cmd, "track": track, "value": val})
            elif cmd == "get_levels":
                levels = self.level_cache.get(track)
                await self.mcp_tx({"source": "bridge", "cmd": cmd, "track": track, **(levels or {})})
            elif cmd == "subscribe_levels":
                self.subscribed_tracks.add(track)
                await self.mcp_tx({"source": "bridge", "status": "ok", "cmd": cmd, "track": track})
            elif cmd == "unsubscribe_levels":
                self.subscribed_tracks.discard(track)
                await self.mcp_tx({"source": "bridge", "status": "ok", "cmd": cmd, "track": track})

        elif cat == "channel":
            if cmd == "add_instrument":
                track = msg.get("track", "new")
                plugin = msg.get("plugin", DEFAULT_PLUGIN)
                res = await self.deep_call({"CMD": "insert_instrument", "TRACK": track, "PLUGIN": plugin})
                await self.mcp_tx({"source": "bridge", "cmd": cmd, **res})

        elif cat == "composition":
            if cmd == "create_pattern":
                track = int(msg.get("track", 1))
                start_qn = float(msg.get("start_qn", 0.0))
                length_qn = float(msg.get("length_qn", 4.0))
                res = await self.deep_call({
                    "CMD": "create_pattern",
                    "TRACK": track,
                    "START_QN": start_qn,
                    "LENGTH_QN": length_qn,
                })
                await self.mcp_tx({"source": "bridge", "cmd": cmd, **res})
            elif cmd == "add_notes":
                track = int(msg.get("track", 1))
                itemguid = msg.get("item_guid", "")
                notes = msg.get("notes", [])
                res = await self.deep_call({
                    "CMD": "add_notes",
                    "TRACK": track,
                    "ITEMGUID": itemguid,
                    "NOTES": notes,
                })
                await self.mcp_tx({"source": "bridge", "cmd": cmd, **res})
        elif cat == "render":
            if cmd == "render_preview":
                length = float(msg.get("length_sec", 4.0))
                fmt    = str(msg.get("format", "wav")).lower()
                res = await self.deep_call({"CMD": "render_preview", "LENGTH_SEC": length, "FORMAT": fmt})
                await self.mcp_tx({"source": "bridge", "cmd": cmd, **res})
        else:
            await self.mcp_tx({"source": "bridge", "status": "error", "cmd": cmd, "error": f"Unknown category '{cat}'"})

    async def start_osc_server(self):
        disp = Dispatcher()
        disp.set_default_handler(self._osc_catchall)
        server = AsyncIOOSCUDPServer(("0.0.0.0", BRIDGE_LISTEN_PORT), disp, asyncio.get_event_loop())
        transport, protocol = await server.create_serve_endpoint()
        print(f"[bridge] listening for REAPER OSC on udp://0.0.0.0:{BRIDGE_LISTEN_PORT}")
        return transport, protocol

    def _osc_catchall(self, address, *args):
        try:
            if m := re.match(r"^/track/(\d+)/(vu|peak|volume|pan)", address):
                track = int(m.group(1))
                kind = m.group(2)
                payload = {}
                if kind in ("vu", "peak"):
                    if len(args) >= 2:
                        payload = {"peakL": float(args[0]), "peakR": float(args[1])}
                    elif len(args) == 1:
                        payload = {"peak": float(args[0])}
                    self.level_cache[track] = payload
                    if (not self.subscribed_tracks) or (track in self.subscribed_tracks):
                        asyncio.create_task(self.mcp_tx({"source": "bridge", "event": "levels", "track": track, **payload}))
        except Exception:
            pass


async def main():
    bridge = ReaperOSCBridge()
    await bridge.connect_mcp()
    osc_transport, _ = await bridge.start_osc_server()
    while True:
        await bridge.connect_mcp()
        await bridge.mcp_rx_loop()
        await asyncio.sleep(1)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("bye")
