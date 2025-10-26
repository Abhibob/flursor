export MCP_URL="ws://127.0.0.1:8765"
export PLANNER=heuristic
export PLANNER_MODEL=gpt-4o-mini
export RENDER_SUPPORTED=0

python3 -m uvicorn api:app --host 127.0.0.1 --port 5055 --log-level info