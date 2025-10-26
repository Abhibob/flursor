import os, json, asyncio, pytest, websockets

WS_URL = os.environ.get("MCP_URL", "ws://127.0.0.1:8765")

async def connect(role, **meta):
    ws = await websockets.connect(WS_URL)
    await ws.send(json.dumps({"hello": role, **meta}))
    hello = json.loads(await asyncio.wait_for(ws.recv(), 2))
    assert hello["status"] == "ok"
    return ws

async def recv_until(ws, pred, timeout=3.0):
    end = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < end:
        msg = json.loads(await asyncio.wait_for(ws.recv(), end - asyncio.get_event_loop().time()))
        if pred(msg):
            return msg
    raise asyncio.TimeoutError("predicate not satisfied")

@pytest.mark.asyncio
async def test_insert_create_addnotes_roundtrip():
    agent = await connect("agent", name="deep")
    bridge = await connect("bridge", daw="reaper")  # or reuse your already-running bridge

    # 1) Insert instrument
    await agent.send(json.dumps({
        "category": "channel",
        "cmd": "add_instrument",
        "track": "new",
        "plugin": "VSTi: ReaSynth"
    }))
    res1 = await recv_until(bridge, lambda m: m.get("cmd") == "add_instrument" or m.get("STATUS"))
    got = await recv_until(agent, lambda m: m.get("cmd") == "add_instrument" and "STATUS" in m)
    assert got["STATUS"] == "ok"

    # 2) Create pattern
    await agent.send(json.dumps({
        "category": "composition",
        "cmd": "create_pattern",
        "track": 1,
        "start_qn": 0.0,
        "length_qn": 4.0
    }))
    create = await recv_until(agent, lambda m: m.get("cmd") == "create_pattern" and "STATUS" in m)
    assert create["STATUS"] == "ok" and "ITEMGUID" in create
    item_guid = create["ITEMGUID"]

    # 3) Add notes
    await agent.send(json.dumps({
        "category": "composition",
        "cmd": "add_notes",
        "track": 1,
        "item_guid": item_guid,
        "notes": [
            {"pitch": 36, "start_qn": 0.0, "end_qn": 0.5, "vel": 110, "chan": 0},
            {"pitch": 38, "start_qn": 1.0, "end_qn": 1.5, "vel": 110, "chan": 0}
        ]
    }))
    addnotes = await recv_until(agent, lambda m: m.get("cmd") == "add_notes" and "STATUS" in m)
    assert addnotes["STATUS"] == "ok"

    await agent.close(); await bridge.close()

@pytest.mark.asyncio
async def test_query_counts_optional():
    agent = await connect("agent", name="query")
    bridge = await connect("bridge", daw="reaper")

    await agent.send(json.dumps({
        "category": "composition",
        "cmd": "count_tracks"
    }))
    try:
        msg = await asyncio.wait_for(agent.recv(), 1.0)
        data = json.loads(msg)
        if data.get("cmd") != "count_tracks":
            pytest.skip("runner didn't implement count_tracks")
        assert data.get("STATUS") == "ok"
        assert int(data.get("TRACKS", 0)) >= 1
    except asyncio.TimeoutError:
        pytest.skip("runner didn't implement count_tracks")

    await agent.close(); await bridge.close()
