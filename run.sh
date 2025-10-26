#!/bin/bash

cd mcp
python3 mcp_server.py &
echo "MCP server started (PID: $!)"
python3 reaper_osc_bridge.py &
echo "Reaper OSC bridge started (PID: $!)"

cd ../agent
python3 -m uvicorn api:app --host 127.0.0.1 --port 5055 --log-level warning &
echo "Agent server started (PID: $!)"

cd ../mosnet
python3 mosnet_api.py --host 127.0.0.1 --port 5008 &
echo "MOSNet server started (PID: $!)"

cd ../ui
npm run dev -- --host 0.0.0.0 --port 4000 &
echo "UI server started (PID: $!)"

echo "All services started in background"