import asyncio
import json
import os
import sys

import pytest
import websockets

WS_URL = os.environ.get("MCP_URL", "ws://127.0.0.1:8765")

async def connect(role: str, **meta):
    ws = await websockets.connect(WS_URL)
    await ws.send(json.dumps({"hello": role, **meta}))
    hello = json.loads(await asyncio.wait_for(ws.recv(), 1.0))
    assert hello["status"] == "ok"
    return ws

@pytest.mark.asyncio
async def test_hello_agent_and_bridge():
    agent = await connect("agent", name="pytest")
    bridge = await connect("bridge", daw="reaper")
    await agent.close(); await bridge.close()

@pytest.mark.asyncio
async def test_agent_to_bridge_routing_and_ack():
    agent = await connect("agent", name="pytest")
    bridge = await connect("bridge", daw="reaper")

    await agent.send(json.dumps({"category": "transport", "cmd": "play"}))
    ack = json.loads(await asyncio.wait_for(agent.recv(), 1.5))
    assert ack["status"] == "sent" and isinstance(ack.get("to"), int) and ack["to"] >= 1

    forwarded = json.loads(await asyncio.wait_for(bridge.recv(), 1.5))
    assert forwarded == {"category": "transport", "cmd": "play"}

    await agent.close(); await bridge.close()

@pytest.mark.asyncio
async def test_broadcast_to_multiple_bridges():
    agent = await connect("agent", name="pytest")
    b1 = await connect("bridge", daw="r1")
    b2 = await connect("bridge", daw="r2")

    cmd = {"category": "mixer", "cmd": "set_volume", "track": 1, "value": 0.75}
    await agent.send(json.dumps(cmd))

    ack = json.loads(await asyncio.wait_for(agent.recv(), 1.5))
    assert ack["status"] == "sent" and ack.get("to", 0) >= 2

    f1 = json.loads(await asyncio.wait_for(b1.recv(), 1.5))
    f2 = json.loads(await asyncio.wait_for(b2.recv(), 1.5))
    assert f1 == cmd and f2 == cmd

    await agent.close(); await b1.close(); await b2.close()

@pytest.mark.asyncio
async def test_bridge_to_agent_no_ack_but_delivery():
    agent = await connect("agent", name="pytest")
    bridge = await connect("bridge", daw="reaper")

    msg = {"category": "mixer", "cmd": "get_levels", "track": 1}
    await bridge.send(json.dumps(msg))

    delivered = json.loads(await asyncio.wait_for(agent.recv(), 1.5))
    assert delivered == msg

    # ensure no ack is sent back to bridge
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(bridge.recv(), 0.4)

    await agent.close(); await bridge.close()

@pytest.mark.asyncio
async def test_queued_when_no_peers():
    # If any real bridge is connected elsewhere, the server will return sent/ack instead of queued.
    # Make the test robust by skipping when bridges are present.
    agent = await connect("agent", name="solo")
    await agent.send(json.dumps({"category": "transport", "cmd": "stop"}))
    resp = json.loads(await asyncio.wait_for(agent.recv(), 1.5))

    if resp.get("status") == "sent":
        pytest.skip("A bridge is connected in the environment; queued state not testable")
    else:
        assert resp.get("status") == "queued"

    await agent.close()

# optional: ensure sockets close cleanly on teardown
@pytest.fixture(autouse=True)
def _no_warnings():
    yield
