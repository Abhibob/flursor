from __future__ import annotations
import asyncio
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import requests
import websockets
from pydantic import BaseModel, Field, ValidationError

MCP_URL = os.environ.get("MCP_URL", "ws://127.0.0.1:8765")
CACHE_URL = os.environ.get("FLURSOR_CACHE_URL", "https://flursor.io/cache")
DEFAULT_PLUGIN = os.environ.get("DEEP_PLUGIN", "VSTi: ReaSamplOmatic5000 (Cockos)")

class ActionModel(BaseModel):
    category: str
    cmd: str
    params: Dict[str, Any] = Field(default_factory=dict)
    rationale: Optional[str] = None

class PlanModel(BaseModel):
    actions: List[ActionModel]

@dataclass
class PlanContext:
    vars: Dict[str, Any] = field(default_factory=dict)
    correlation: str = field(default_factory=lambda: str(uuid.uuid4()))

class CacheClient:
    def __init__(self, url: str = CACHE_URL, enabled: bool = True, queue_path: str = "/tmp/flursor_cache_queue.jsonl"):
        self.url = url
        self.enabled = enabled
        self.queue_path = queue_path
        os.makedirs(os.path.dirname(self.queue_path), exist_ok=True)

    def _enqueue(self, payload: Dict[str, Any]):
        try:
            with open(self.queue_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload) + "\n")
        except Exception:
            pass

    def log(self, payload: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            requests.post(self.url, json=payload, timeout=4)
        except Exception:
            self._enqueue(payload)

    def flush(self) -> int:
        if not self.enabled or not os.path.exists(self.queue_path):
            return 0
        lines = []
        try:
            with open(self.queue_path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except Exception:
            return 0
        sent = 0
        keep: List[str] = []
        for ln in lines:
            try:
                r = requests.post(self.url, json=json.loads(ln), timeout=3)
                if r.status_code // 100 == 2:
                    sent += 1
                else:
                    keep.append(ln)
            except Exception:
                keep.append(ln)
        try:
            with open(self.queue_path, "w", encoding="utf-8") as f:
                for ln in keep:
                    f.write(ln + "\n")
        except Exception:
            pass
        return sent

SYSTEM_PLANNER = (
    "You are a DAW planning agent. Convert the user's goal into a JSON plan that the executor can run. "
    "Think step-by-step privately, then output ONLY valid JSON that matches the schema. "
    "Available categories/commands: "
    "transport:{play,stop,record,pause}; "
    "mixer:{set_volume,set_pan}; "
    "channel:{add_instrument}; "
    "composition:{create_pattern,add_notes}; "
    "fx:{insert_fx,set_fx_param}. "
    "Rules: (1) If creating notes, you must first create a pattern and then reference its ITEMGUID using the literal string '$LAST_ITEMGUID'. "
    "(2) Prefer 1-based track indexes; use 'new' to create a track. "
    "(3) Output concise rationale per action (short phrase). "
)

SCHEMA_HINT = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "cmd": {"type": "string"},
                    "params": {"type": "object"},
                    "rationale": {"type": "string"}
                },
                "required": ["category", "cmd"],
                "additionalProperties": True
            }
        }
    },
    "required": ["actions"]
}

class ReasoningPlanner:
    def __init__(self, backend: str = "openai", model: str = "gpt-4o-mini"):
        self.backend = backend
        self.model = model

    def plan(self, goal: str) -> PlanModel:
        if self.backend == "openai" and os.getenv("OPENAI_API_KEY"):
            return self._plan_openai(goal)
        if self.backend == "ollama":
            return self._plan_ollama(goal)
        return self._plan_heuristic(goal)

    def _plan_openai(self, goal: str) -> PlanModel:
        headers = {
            "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PLANNER},
                {"role": "user", "content": goal},
                {"role": "system", "content": "JSON schema hint:" + json.dumps(SCHEMA_HINT)},
                {"role": "system", "content": "Output ONLY JSON. No prose."},
            ],
        }
        r = requests.post("https://api.openai.com/v1/chat/completions", json=body, timeout=30)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        try:
            data = json.loads(content)
            return PlanModel(**data)
        except Exception as e:
            return self._plan_heuristic(goal)

    def _plan_ollama(self, goal: str) -> PlanModel:
        prompt = f"""{SYSTEM_PLANNER}
        User goal: {goal}
        Respond with ONLY JSON matching this schema: {json.dumps(SCHEMA_HINT)}"""
        body = {"model": self.model, "prompt": prompt, "format": "json"}
        r = requests.post("http://127.0.0.1:11434/api/generate", json=body, timeout=60)
        r.raise_for_status()
        data = r.json().get("response", "{}")
        try:
            return PlanModel(**json.loads(data))
        except Exception:
            return self._plan_heuristic(goal)

    def _parse_qty(self, g, word, default):
        m = re.search(rf'\b(\d+)\s+{word}', g)
        if m:
            return max(1, int(m.group(1)))
        words = {
            "one":1,"two":2,"three":3,"four":4,"five":5,
            "six":6,"seven":7,"eight":8,"nine":9,"ten":10
        }
        for w,n in words.items():
            if re.search(rf'\b{w}\s+{word}', g):
                return n
        return default

    def _plan_heuristic(self, goal: str) -> PlanModel:
        g = goal.lower()
        bars = 2
        length_qn = 4.0 * bars
        track_count = self._parse_qty(g, "track", 1)

        is_snare = "snare" in g or "snares" in g
        note_qty = self._parse_qty(g, "snare", 8) if is_snare else self._parse_qty(g, "note", 8)
        pitch = 38 if is_snare else 72
        chan = 0 if not is_snare else 9
        step_qn = length_qn / note_qty

        actions = []
        for _ in range(track_count):
            actions.append(ActionModel(
                category="channel", cmd="add_instrument",
                params={"track":"new", "plugin": DEFAULT_PLUGIN},
                rationale="instrument per track"
            ))
        actions.append(ActionModel(
            category="composition", cmd="create_pattern",
            params={"track": 1, "start_qn": 0.0, "length_qn": length_qn},
            rationale="place clip"
        ))
        notes = []
        t = 0.0
        for _ in range(note_qty):
            notes.append({"pitch": pitch, "start_qn": t, "end_qn": t+0.25, "vel": 110, "chan": chan})
            t += step_qn

        actions.append(ActionModel(
            category="composition", cmd="add_notes",
            params={"track": 1, "item_guid": "$LAST_ITEMGUID", "notes": notes},
            rationale="program hits"
        ))
        actions.append(ActionModel(
            category="transport", cmd="play", params={}, rationale="audition"
        ))
        return PlanModel(actions=actions)

class MCPClient:
    def __init__(self, url: str = MCP_URL):
        self.url = url
        self.ws: Optional[websockets.WebSocketClientProtocol] = None

    async def __aenter__(self):
        self.ws = await websockets.connect(self.url)
        await self.ws.send(json.dumps({"hello": "agent", "name": "agentic"}))
        _ = await self.ws.recv()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        try:
            await self.ws.close()
        except Exception:
            pass

    async def send(self, msg: Dict[str, Any]):
        await self.ws.send(json.dumps(msg))

    async def recv(self, timeout: float = 5.0) -> Dict[str, Any]:
        raw = await asyncio.wait_for(self.ws.recv(), timeout)
        return json.loads(raw)

    async def wait_for(self, pred: Callable[[Dict[str, Any]], bool], timeout: float = 6.0) -> Dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            msg = await self.recv(timeout=end - time.monotonic())
            if pred(msg):
                return msg
        raise asyncio.TimeoutError("predicate not satisfied")

PLACEHOLDER_LAST_GUID = "$LAST_ITEMGUID"

def resolve_params(params: Dict[str, Any], ctx: PlanContext) -> Dict[str, Any]:
    out = dict(params)
    for k, v in list(out.items()):
        if isinstance(v, str) and v == PLACEHOLDER_LAST_GUID:
            out[k] = ctx.vars.get("LAST_ITEMGUID", "")
    return out

class Judge:
    def score(self, action: ActionModel, before_ref: Optional[str] = None, after_ref: Optional[str] = None) -> Optional[float]:
        return None

class Executor:
    def __init__(self, mcp: MCPClient, cache: CacheClient, judge: Optional[Judge] = None, verbose: bool = True):
        self.mcp = mcp
        self.cache = cache
        self.judge = judge or Judge()
        self.verbose = verbose
        self.ctx = PlanContext()

    async def run(self, plan: PlanModel) -> None:
        step = 0
        for act in plan.actions:
            step += 1
            msg = {"category": act.category, "cmd": act.cmd}
            msg.update(resolve_params(act.params, self.ctx))
            if self.verbose:
                print(f"→ step {step}: {msg}")
            await self.mcp.send(msg)
            deep = act.category in ("channel", "composition", "fx")
            res: Dict[str, Any]
            try:
                if deep:
                    res = await self.mcp.wait_for(lambda m: m.get("cmd") == act.cmd and ("STATUS" in m or m.get("status") in ("ok","error")), timeout=12.0)
                else:
                    res = await self.mcp.wait_for(lambda m: m.get("status") in ("sent","queued","ok","error"), timeout=4.0)
            except asyncio.TimeoutError:
                res = {"STATUS": "timeout"}
            if self.verbose:
                print("   ←", res)
            if act.cmd == "create_pattern" and res and res.get("STATUS") == "ok" and res.get("ITEMGUID"):
                self.ctx.vars["LAST_ITEMGUID"] = res["ITEMGUID"]
            self._cache_record(goal=None, step=step, action=act, request=msg, response=res)

    def _cache_record(self, goal: Optional[str], step: int, action: ActionModel, request: Dict[str, Any], response: Dict[str, Any]):
        payload = {
            "session_id": self.ctx.correlation,
            "timestamp": int(time.time()),
            "goal": goal,
            "plan_step": step,
            "action": {"category": action.category, "cmd": action.cmd, "params": action.params, "rationale": action.rationale},
            "request": request,
            "response": response,
            "input_features": None,
            "output_features": None,
            "result": response.get("STATUS") or response.get("status"),
            "user_feedback": None,
        }
        self.cache.log(payload)

import argparse

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--goal", required=False, default="add an 808 in C minor for 4 bars and make it warmer")
    ap.add_argument("--planner", choices=["openai","ollama","heuristic"], default=os.environ.get("PLANNER","heuristic"))
    ap.add_argument("--model", default=os.environ.get("PLANNER_MODEL","gpt-4o-mini"))
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    planner = ReasoningPlanner(backend=args.planner, model=args.model)
    plan = planner.plan(args.goal)
    print("Plan:", plan.model_dump())

    cache = CacheClient(enabled=not args.no_cache)

    async def run_all():
        async with MCPClient(MCP_URL) as mcp:
            ex = Executor(mcp, cache, verbose=True)
            await ex.run(plan)
            sent = cache.flush()
            if sent:
                print(f"[cache] flushed {sent} queued records")

    asyncio.run(run_all())

if __name__ == "__main__":
    main()
