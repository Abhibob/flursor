import asyncio
import json
import websockets
from websockets.exceptions import ConnectionClosed

HOST = "127.0.0.1"
PORT = 8765

clients = {}


def peers(role):
    return [ws for ws, info in clients.items() if info.get("role") == role]


async def register(ws):
    try:
        raw = await asyncio.wait_for(ws.recv(), timeout=10)
        hello = json.loads(raw)
        role = hello.get("hello")
        if role not in ("agent", "bridge"):
            await ws.send(json.dumps({"status": "error", "error": "First message must be a hello with role 'agent' or 'bridge'"}))
            return False
        clients[ws] = {"role": role, "meta": {k: v for k, v in hello.items() if k != "hello"}}
        await ws.send(json.dumps({"status": "ok", "role": role}))
        print(f"+ {role} connected: {clients[ws]['meta']}")
        return True
    except Exception:
        return False


async def handler(ws):
    ok = await register(ws)
    if not ok:
        await ws.close()
        return
    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except Exception:
                await ws.send(json.dumps({"status": "error", "error": "invalid json"}))
                continue

            role = clients[ws]["role"]
            if role == "agent":
                targets = peers("bridge")
            else:
                targets = peers("agent")

            if not targets:
                await ws.send(json.dumps({"status": "queued", "note": "no peers online"}))
            else:
                data = json.dumps(msg)
                await asyncio.gather(*[t.send(data) for t in targets])
                if role == "agent":
                    await ws.send(json.dumps({"status": "sent", "to": len(targets)}))
    except ConnectionClosed:
        pass
    finally:
        info = clients.pop(ws, None)
        if info:
            print(f"- {info['role']} disconnected")

async def main():
    print(f"MCP server listening on ws://{HOST}:{PORT}")
    async with websockets.serve(handler, HOST, PORT):
        await asyncio.Future()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("bye")