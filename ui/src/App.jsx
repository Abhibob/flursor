import React, { useEffect, useRef, useState } from "react";
import { Send, Plug, Settings, Activity, Loader2, Server, TrendingUp, TrendingDown } from "lucide-react";

const niceTime = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const Bubble = ({ role, text, time }) => (
  <div className={`flex ${role === "user" ? "justify-end" : "justify-start"}`}>
    <div className={`max-w-[80%] rounded-2xl px-4 py-3 mb-3 shadow ${role === "user" ? "bg-blue-600 text-white" : "bg-zinc-100 dark:bg-zinc-800 dark:text-zinc-100"}`}>
      <div className="whitespace-pre-wrap leading-relaxed">{text}</div>
      <div className={`mt-1 text-[11px] opacity-60 ${role === "user" ? "text-white" : "text-zinc-500"}`}>{time || niceTime()}</div>
    </div>
  </div>
);

const Tag = ({ icon: Icon, children, tone = "neutral" }) => {
  const cls = tone === "good" ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/20 dark:text-emerald-300"
            : tone === "bad" ? "bg-red-50 text-red-700 dark:bg-red-900/20 dark:text-red-300"
            : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300";
  return (
    <span className={`inline-flex items-center gap-1 text-xs px-2 py-1 rounded-full ${cls}`}>
      {Icon && <Icon className="h-3.5 w-3.5"/>}{children}
    </span>
  );
};

export default function AgentChatUI() {
  const [messages, setMessages] = useState([{ id: 1, role: "agent", text: "Hey! Tell me what to make — e.g. '808 in C minor at 140 bpm for 4 bars and warm the mix'.", time: niceTime() }]);
  const [input, setInput] = useState("");
  const [sessionId] = useState(() => Math.random().toString(36).slice(2));
  const [sending, setSending] = useState(false);

  const [apiBase, setApiBase] = useState("/api");
  const [mcpUrl, setMcpUrl] = useState("ws://127.0.0.1:8765");
  const [connectMcp, setConnectMcp] = useState(false);

  const [mcpStatus, setMcpStatus] = useState("disconnected");
  const mcpRef = useRef(null);

  const streamRef = useRef(null);
  const listRef = useRef(null);

  const [mosInfo, setMosInfo] = useState(null);

  const scrollToBottom = () => {
    requestAnimationFrame(() => listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" }));
  };
  useEffect(scrollToBottom, [messages.length]);

  useEffect(() => {
    if (!connectMcp) { try { mcpRef.current?.close?.(); } catch {} setMcpStatus("disconnected"); return; }
    try {
      const ws = new WebSocket(mcpUrl);
      mcpRef.current = ws;
      ws.onopen = () => { setMcpStatus("connected"); ws.send(JSON.stringify({ hello: "agent", name: "ui" })); };
      ws.onmessage = (e) => {
        try {
          const msg = JSON.parse(e.data);
          if (msg.status === "ok" && msg.role) return; // hello
          if (msg.category || msg.cmd || msg.STATUS) {
            setMessages((m) => m.concat([{ id: Date.now()+Math.random(), role: "agent", text: `⚙️ ${JSON.stringify(msg)}`, time: niceTime() }]));
          }
        } catch {}
      };
      ws.onclose = () => setMcpStatus("disconnected");
      ws.onerror = () => setMcpStatus("error");
      return () => ws.close();
    } catch {
      setMcpStatus("error");
    }
  }, [connectMcp, mcpUrl]);

  const startStream = () => {
    try {
      const es = new EventSource(`${apiBase.replace(/\/$/, "")}/stream?session=${sessionId}`);
      streamRef.current = es;
      es.onmessage = (e) => {
        try {
          const data = JSON.parse(e.data);
          if (data.type === "log" || data.type === "event") {
            setMessages((m) => m.concat([{ id: Date.now()+Math.random(), role: "agent", text: data.text, time: niceTime() }]));
          } else if (data.type === "mos") {
            setMosInfo({ before: data.mos_before, after: data.mos_after, delta: data.delta, improved: !!data.improved });
          } else if (data.type === "final") {
            setMessages((m) => m.concat([{ id: Date.now()+Math.random(), role: "agent", text: `✅ ${data.text}`, time: niceTime() }]));
          }
        } catch {}
      };
      es.onerror = () => { /* keep-alive */ };
    } catch {
      // stays in mock mode
    }
  };
  const stopStream = () => { try { streamRef.current?.close?.(); } catch {} };

  const send = async () => {
    if (!input.trim()) return;
    const userText = input.trim();
    setInput("");
    setMessages((m) => m.concat([{ id: Date.now(), role: "user", text: userText, time: niceTime() }]));
    setSending(true);

    let usedBackend = false;
    try {
      startStream();
      const res = await fetch(`${apiBase.replace(/\/$/, "")}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sessionId, message: userText })
      });
      usedBackend = res.ok;
    } catch {}

    if (!usedBackend) {
      const idBase = Date.now()+Math.random();
      const steps = [
        "Thinking about your goal…",
        "Plan: add instrument → create pattern → add notes",
        "Result: STATUS=ok (mock)",
        "Rendering before/after (mock)",
      ];
      for (const s of steps) {
        await new Promise(r => setTimeout(r, 500));
        setMessages((m) => m.concat([{ id: idBase + Math.random(), role: "agent", text: s, time: niceTime() }]));
      }
      setMosInfo({ before: 3.85, after: 4.12, delta: 0.27, improved: true });
      setMessages((m) => m.concat([{ id: idBase + 9999, role: "agent", text: "Done — MOS improved (Δ=+0.27).", time: niceTime() }]));
    }

    setSending(false);
  };

  return (
    <div style={{ minHeight: '100vh', width: '100%', backgroundColor: '#fafafa', color: '#000', padding: '20px' }}>
      <h1 style={{ fontSize: '32px', color: '#000', marginBottom: '20px' }}>DAW Agent Chat</h1>
      <div className="mx-auto max-w-6xl px-4 py-6 grid grid-cols-1 md:grid-cols-[1fr,360px] gap-4">
        <div className="rounded-3xl border border-zinc-200 dark:border-zinc-800 bg-white/70 dark:bg-zinc-900/60 backdrop-blur shadow-sm flex flex-col h-[85vh]">
          <header className="p-4 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <div className={`h-2.5 w-2.5 rounded-full ${mcpStatus === "connected" ? "bg-emerald-500" : mcpStatus === "error" ? "bg-red-500" : "bg-zinc-400"}`}/>
              <h1 className="font-semibold tracking-tight">DAW Agent Chat</h1>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <Tag icon={Server}>API: {apiBase.replace("http://","")}</Tag>
              <Tag icon={Plug}>MCP: {connectMcp ? mcpUrl.replace("ws://", "") : "off"}</Tag>
            </div>
          </header>

          <main ref={listRef} className="flex-1 overflow-y-auto p-4">
            {messages.map(m => <Bubble key={m.id} role={m.role} text={m.text} time={m.time} />)}
            {sending && (
              <div className="flex justify-start">
                <div className="text-xs text-zinc-500 flex items-center gap-2"><Loader2 className="h-3.5 w-3.5 animate-spin"/> working…</div>
              </div>
            )}
          </main>

          <footer className="p-3 border-t border-zinc-200 dark:border-zinc-800">
            <div className="flex items-center gap-2">
              <input
                value={input}
                onChange={(e)=>setInput(e.target.value)}
                onKeyDown={(e)=>{ if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }}
                placeholder="Tell the agent what to do…"
                className="flex-1 rounded-xl bg-zinc-100 dark:bg-zinc-800 px-4 py-3 outline-none focus:ring-2 ring-blue-500/40"
              />
              <button onClick={send} disabled={sending || !input.trim()} className="rounded-xl px-4 py-3 bg-blue-600 text-white disabled:opacity-50 hover:bg-blue-700 transition">
                <Send className="h-5 w-5"/>
              </button>
            </div>
          </footer>
        </div>

        <aside className="rounded-3xl border border-zinc-200 dark:border-zinc-800 bg-white/60 dark:bg-zinc-900/60 backdrop-blur shadow-sm p-4 h-[85vh] flex flex-col">
          <h2 className="font-semibold mb-2 flex items-center gap-2"><Settings className="h-4 w-4"/> Controls</h2>
          <div className="space-y-3 text-sm">
            <label className="block">
              <div className="mb-1 text-xs opacity-70">Controller API Base</div>
              <input value={apiBase} onChange={e=>setApiBase(e.target.value)} className="w-full rounded-lg bg-zinc-100 dark:bg-zinc-800 px-3 py-2"/>
            </label>
            <label className="block">
              <div className="mb-1 text-xs opacity-70">MCP WebSocket URL</div>
              <input value={mcpUrl} onChange={e=>setMcpUrl(e.target.value)} className="w-full rounded-lg bg-zinc-100 dark:bg-zinc-800 px-3 py-2"/>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={connectMcp} onChange={e=>setConnectMcp(e.target.checked)} />
              <span>Connect to MCP (listen to live DAW events)</span>
            </label>
            <div className="pt-2 flex flex-wrap gap-2">
              <button onClick={()=>setMessages([messages[0]])} className="px-3 py-2 rounded-lg bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700">Clear chat</button>
              <button onClick={()=>setMosInfo(null)} className="px-3 py-2 rounded-lg bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700">Clear MOS</button>
            </div>
          </div>
          <div className="mt-4 p-4 rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white/70 dark:bg-zinc-900/50">
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2 font-semibold"><Activity className="h-4 w-4"/> Evaluation</div>
              {mosInfo ? (
                mosInfo.improved ? (
                  <Tag icon={TrendingUp} tone="good">Improved +{(mosInfo.delta ?? 0).toFixed(2)}</Tag>
                ) : (
                  <Tag icon={TrendingDown} tone="bad">No improvement {(mosInfo.delta ?? 0).toFixed(2)}</Tag>
                )
              ) : (
                <Tag icon={Activity}>Waiting…</Tag>
              )}
            </div>
            {mosInfo ? (
              <div className="grid grid-cols-3 gap-3 text-center">
                <div className="p-2 rounded-lg bg-zinc-100 dark:bg-zinc-800">
                  <div className="text-xs opacity-70">Before</div>
                  <div className="text-lg font-semibold">{(mosInfo.before ?? 0).toFixed(2)}</div>
                </div>
                <div className="p-2 rounded-lg bg-zinc-100 dark:bg-zinc-800">
                  <div className="text-xs opacity-70">After</div>
                  <div className="text-lg font-semibold">{(mosInfo.after ?? 0).toFixed(2)}</div>
                </div>
                <div className={`p-2 rounded-lg ${mosInfo.improved ? 'bg-emerald-50 dark:bg-emerald-900/30' : 'bg-red-50 dark:bg-red-900/30'}`}>
                  <div className="text-xs opacity-70">Δ MOS</div>
                  <div className={`text-lg font-semibold ${mosInfo.improved ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400'}`}>{(mosInfo.delta ?? 0).toFixed(2)}</div>
                </div>
              </div>
            ) : (
              <div className="text-xs opacity-70">Ask the agent to render a 4‑bar preview to compute MOS.</div>
            )}
          </div>

          <div className="mt-6 text-xs opacity-70 leading-relaxed">
            <p className="mb-2">Backend contract:</p>
            <pre className="bg-zinc-100 dark:bg-zinc-800 p-3 rounded-lg overflow-x-auto whitespace-pre-wrap">{`POST /chat {"sessionId":"...", "message":"..."}
GET  /stream?session={sessionId} (SSE) ⇒ events: {type: 'log'|'event'|'mos'|'final', text: '…'}`}</pre>
          </div>

          <div className="mt-auto pt-4 text-[11px] opacity-60">
            Flursor, the platform for agentic audio engineering.
          </div>
        </aside>
      </div>
    </div>
  );
}
