from __future__ import annotations
import asyncio
import json
import os
import time
from typing import Any, Dict, Optional

import requests
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agentic import ReasoningPlanner, MCPClient, Executor, CacheClient, PlanModel
from agentic_mos_judge import MOSJudgeRemote

MCP_URL = os.environ.get("MCP_URL", "ws://127.0.0.1:8765")
MOS_API = os.environ.get("MOS_API", "http://127.0.0.1:5008")
PLANNER = os.environ.get("PLANNER", "heuristic")
PLANNER_MODEL = os.environ.get("PLANNER_MODEL", "gpt-4o-mini")
RENDER_SUPPORTED = True

app = FastAPI(title="Agent Controller API", version="0.1.0")


_sessions: dict[str, asyncio.Queue] = {}

def q_for(session: str) -> asyncio.Queue:
    q = _sessions.get(session)
    if q is None:
        q = asyncio.Queue()
        _sessions[session] = q
    return q

class ChatIn(BaseModel):
    sessionId: str
    message: str

@app.get("/health")
def health():
    return {
        "status": "ok",
        "mcp_url": MCP_URL,
        "mos_api": MOS_API,
        "planner": PLANNER,
        "model": PLANNER_MODEL,
        "render_supported": RENDER_SUPPORTED,
    }

@app.post("/chat")
async def chat(body: ChatIn):
    asyncio.create_task(run_session(body.sessionId, body.message))
    return {"accepted": True, "sessionId": body.sessionId}

@app.get("/stream")
async def stream(session: str):
    q = q_for(session)
    async def gen():
        yield f"data: {json.dumps({'type':'log','text':'connected'})}\n\n"
        while True:
            ev = await q.get()
            yield f"data: {json.dumps(ev)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


async def run_session(session: str, goal: str):
    q = q_for(session)
    def emit(ev: Dict[str, Any]):
        try:
            q.put_nowait(ev)
        except Exception:
            pass

    emit({"type": "log", "text": f"Planning: {goal}"})

    planner = ReasoningPlanner(backend=PLANNER, model=PLANNER_MODEL)
    try:
        plan: PlanModel = planner.plan(goal)
    except Exception as e:
        emit({"type":"final","text": f"Planner failed: {e}"})
        return

    emit({"type": "event", "text": f"Plan: {json.dumps(plan.model_dump())}"})

    cache = CacheClient()
    judge = MOSJudgeRemote(api_base=MOS_API)

    before_path: Optional[str] = None
    after_path: Optional[str] = None

    async with MCPClient(MCP_URL) as mcp:
        if RENDER_SUPPORTED:
            print("Rendering BEFORE preview…")
            emit({"type":"log","text":"Rendering BEFORE preview…"})
            before_path = await try_render_preview(mcp, length_sec=4.0, fmt="wav", emit=emit)
            if before_path:
                emit({"type":"event","text":f"Before rendered: {before_path}"})
        else:
            print("Rendering not supported")
        ex = Executor(mcp, cache, verbose=False)
        step_no = 0
        for act in plan.actions:
            step_no += 1
            req = {"category": act.category, "cmd": act.cmd}
            req.update(act.params or {})
            emit({"type":"log","text": f"→ step {step_no} {req}"})

            await mcp.send(req)
            deep = act.category in ("channel","composition","fx")
            try:
                if deep:
                    res = await mcp.wait_for(lambda m: m.get("cmd") == act.cmd and ("STATUS" in m or m.get("status") in ("ok","error")), timeout=12.0)
                else:
                    res = await mcp.wait_for(lambda m: m.get("status") in ("sent","queued","ok","error"), timeout=4.0)
            except asyncio.TimeoutError:
                res = {"STATUS":"timeout"}
            emit({"type":"event","text": f"← {res}"})

        if RENDER_SUPPORTED:
            emit({"type":"log","text":"Rendering AFTER preview…"})
            after_path = await try_render_preview(mcp, length_sec=4.0, fmt="wav", emit=emit)
            if after_path:
                emit({"type":"event","text":f"After rendered: {after_path}"})

    mos_payload = None
    print(f"before_path: {before_path}")
    print(f"after_path: {after_path}")
    if before_path and after_path:
        try:
            mos_before = await score_local(judge, before_path)
            mos_after  = await score_local(judge, after_path)
            delta = round(mos_after - mos_before, 3)
            improved = delta > 0.0
            mos_payload = {
                "type":"mos",
                "mos_before": round(mos_before,3),
                "mos_after": round(mos_after,3),
                "delta": delta,
                "improved": improved,
            }
            emit(mos_payload)
        except Exception as e:
            print(f"MOS scoring failed: {e}")
            emit({"type":"log","text": f"MOS scoring failed: {e}"})

    if mos_payload:
        verdict = "improved ✅" if mos_payload["improved"] else "did not improve ❌"
        emit({"type":"final","text": f"Done — MOS {verdict} (Δ={mos_payload['delta']:+.3f})"})
    else:
        emit({"type":"final","text": "Done (no MOS — rendering disabled or failed)"})


async def try_render_preview(mcp: MCPClient, *, length_sec: float, fmt: str, emit) -> Optional[str]:
    try:
        req = {"category":"render","cmd":"render_preview","length_sec": float(length_sec), "format": fmt}
        await mcp.send(req)
        res = await mcp.wait_for(
            lambda m: m.get("cmd") == "render_preview" and ("STATUS" in m or m.get("status")),
            timeout=30.0,
        )
        status = res.get("STATUS") or res.get("status")
        path = res.get("path") or res.get("PATH")
        if status == "ok" and path:
            return str(path)
        emit({"type":"log","text": f"Render failed: {res}"})
        print(f"Render failed: {res}")
        return None
    except Exception as e:
        emit({"type":"log","text": f"Render exception: {e}"})
        print(f"Render exception: {e}")
        return None

async def score_local(judge: MOSJudgeRemote, path: str) -> float:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, judge.score_file, path)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=5055)
