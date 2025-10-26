local resource = reaper.GetResourcePath()
local mcpdir = resource .. "/mcp"
local ctrl = mcpdir .. "/control.txt"
local resf = mcpdir .. "/result.txt"

local function ensure_dir()
  reaper.RecursiveCreateDirectory(mcpdir, 0)
end

local last_seq = 0

local function read_kv(path)
  local t = {}
  local f = io.open(path, "r")
  if not f then return nil end
  for line in f:lines() do
    local eq = string.find(line, "=")
    if eq then
      local k = string.sub(line, 1, eq-1)
      local v = string.sub(line, eq+1)
      t[k] = v
    end
  end
  f:close()
  return t
end

local function write_result(tbl)
  local f = io.open(resf, "w")
  if not f then return end
  for k,v in pairs(tbl) do
    f:write(k .. "=" .. tostring(v) .. "\n")
  end
  f:close()
end

local function get_track(track)
  if track == "new" then
    local idx = reaper.CountTracks(0)
    reaper.InsertTrackAtIndex(idx, true)
    return reaper.GetTrack(0, idx)
  else
    local n = tonumber(track) or 1
    return reaper.GetTrack(0, math.max(0, n-1))
  end
end

local function insert_instrument(track_spec, plugin_name)
  local tr = get_track(track_spec)
  if not tr then return false, "no track" end
  local fxidx = reaper.TrackFX_AddByName(tr, plugin_name, false, -1)
  if fxidx == -1 then
    return false, "plugin not found: " .. plugin_name
  end
  reaper.SetMediaTrackInfo_Value(tr, "I_RECARM", 1)
  reaper.SetMediaTrackInfo_Value(tr, "I_RECMON", 1)
  reaper.SetMediaTrackInfo_Value(tr, "I_RECMODE", 0)
  return true, fxidx
end

local function qn_to_time(qn)
  return reaper.TimeMap2_QNToTime(0, qn)
end

local function create_pattern(track_num, start_qn, length_qn)
  local tr = get_track(track_num)
  if not tr then return false, "no track" end
  local t0 = qn_to_time(start_qn)
  local t1 = qn_to_time(start_qn + length_qn)
  local item = reaper.CreateNewMIDIItemInProj(tr, t0, t1, false)
  if not item then return false, "failed to create MIDI item" end
  local ok, guid = reaper.GetSetMediaItemInfo_String(item, "GUID", "", false)
  return true, guid, item
end

local function add_notes(track_num, item_guid, notes)
  local tr = get_track(track_num)
  if not tr then return false, "no track" end

  local item = nil
  if item_guid and item_guid ~= "" then
    local cnt = reaper.CountMediaItems(0)
    for i=0,cnt-1 do
      local it = reaper.GetMediaItem(0, i)
      local ok, g = reaper.GetSetMediaItemInfo_String(it, "GUID", "", false)
      if ok and g == item_guid then item = it break end
    end
  end
  if not item then
    local cnt = reaper.CountTrackMediaItems(tr)
    if cnt > 0 then item = reaper.GetTrackMediaItem(tr, cnt-1) end
  end
  if not item then return false, "no target item" end

  local take = reaper.GetActiveTake(item)
  if not take then return false, "no active take" end

  for _,n in ipairs(notes) do
    local pitch = n.pitch or 60
    local s_qn = n.start_qn or 0.0
    local e_qn = n.end_qn or (s_qn + 0.5)
    local vel = n.vel or 100
    local chan = n.chan or 0
    local s_ppq = reaper.MIDI_GetPPQPosFromProjQN(take, s_qn)
    local e_ppq = reaper.MIDI_GetPPQPosFromProjQN(take, e_qn)
    reaper.MIDI_InsertNote(take, true, false, s_ppq, e_ppq, chan, pitch, vel, true)
  end
  reaper.MIDI_Sort(take)
  return true
end

local function find_item_by_guid(guid)
  local cnt = reaper.CountMediaItems(0)
  for i=0,cnt-1 do
    local it = reaper.GetMediaItem(0, i)
    local ok, g = reaper.GetSetMediaItemInfo_String(it, "GUID", "", false)
    if ok and g == guid then return it end
  end
  return nil
end

local function parse_notes()
  local notes = {}
  local f = io.open(ctrl, "r")
  if f then
    for line in f:lines() do
      if string.sub(line,1,5) == "NOTE=" then
        local rest = string.sub(line,6)
        local p, s, e, vel, ch = string.match(rest, "([^,]+),([^,]+),([^,]+),([^,]+),([^,]+)")
        table.insert(notes, {
          pitch = tonumber(p) or 60,
          start_qn = tonumber(s) or 0.0,
          end_qn = tonumber(e) or 0.5,
          vel = tonumber(vel) or 100,
          chan = tonumber(ch) or 0,
        })
      end
    end
    f:close()
  end
  return notes
end

local function process_once()
  ensure_dir()
  local kv = read_kv(ctrl)
  if not kv then return end
  local seq = tonumber(kv["SEQ"] or 0) or 0
  if seq == 0 or seq == last_seq then return end

  local cmd = kv["CMD"]
  local result = { SEQ = seq }

  if cmd == "insert_instrument" then
    local track = kv["TRACK"] or "new"
    local plugin = kv["PLUGIN"] or "VSTi: ReaSynth (Cockos)"
    local ok, fxidx_or_err = insert_instrument(track, plugin)
    if ok then
      result.STATUS = "ok"; result.MESSAGE = "instrument inserted"; result.FXINDEX = fxidx_or_err
    else
      result.STATUS = "error"; result.MESSAGE = fxidx_or_err
    end

  elseif cmd == "create_pattern" then
    local track = tonumber(kv["TRACK"] or 1) or 1
    local s = tonumber(kv["START_QN"] or 0.0) or 0.0
    local l = tonumber(kv["LENGTH_QN"] or 4.0) or 4.0
    local ok, guid_or_err = create_pattern(track, s, l)
    if ok then
      result.STATUS = "ok"; result.ITEMGUID = guid_or_err; result.MESSAGE = "pattern created"
    else
      result.STATUS = "error"; result.MESSAGE = guid_or_err
    end

  elseif cmd == "add_notes" then
    local track = tonumber(kv["TRACK"] or 1) or 1
    local guid = kv["ITEMGUID"] or ""
    local notes = parse_notes()
    local ok, err = add_notes(track, guid, notes)
    if ok then
      result.STATUS = "ok"; result.MESSAGE = "notes added"
    else
      result.STATUS = "error"; result.MESSAGE = err or "failed"
    end

  elseif cmd == "count_tracks" then
    result.STATUS = "ok"
    result.TRACKS = reaper.CountTracks(0)

  elseif cmd == "count_track_items" then
    local track = tonumber(kv["TRACK"] or 1) or 1
    local tr = get_track(track)
    if not tr then result.STATUS="error"; result.MESSAGE="no track"
    else
      result.STATUS = "ok"
      result.ITEMS = reaper.CountTrackMediaItems(tr)
    end

  elseif cmd == "count_item_notes" then
    local guid = kv["ITEMGUID"] or ""
    local it = find_item_by_guid(guid)
    if not it then result.STATUS="error"; result.MESSAGE="no item"
    else
      local take = reaper.GetActiveTake(it)
      if not take then result.STATUS="error"; result.MESSAGE="no take"
      else
        local retval, note_cnt, cc_cnt, text_cnt = reaper.MIDI_CountEvts(take)
        result.STATUS = "ok"
        result.NOTES = note_cnt
      end
    end

  elseif cmd == "render_preview" then
    local length_sec = tonumber(kv["LENGTH_SEC"] or kv["SECONDS"] or "4.0") or 4.0
    local fmt = (kv["FORMAT"] or "wav"):lower()
    if fmt ~= "wav" and fmt ~= "mp3" then fmt = "wav" end

    
    local renders_dir = mcpdir .. "/renders"
    reaper.RecursiveCreateDirectory(renders_dir, 0)
    local ts = tostring(math.floor(reaper.time_precise() * 1000))
    local ext = (fmt == "mp3") and "mp3" or "wav"
    local outfile = renders_dir .. "/preview_" .. ts .. "." .. ext

    
    local proj = 0
    local function getS(key) local _, v = reaper.GetSetProjectInfo_String(proj, key, "", false); return v end
    local function getN(key) local v = reaper.GetSetProjectInfo(proj, key, 0, false); return v end
    local function setS(key, v) reaper.GetSetProjectInfo_String(proj, key, v, true) end
    local function setN(key, v) reaper.GetSetProjectInfo(proj, key, v, true) end

    local old_file    = getS("RENDER_FILE")
    local old_format  = getS("RENDER_FORMAT")
    local old_bounds  = getN("RENDER_BOUNDSFLAG")
    local old_start   = getN("RENDER_STARTPOS")
    local old_end     = getN("RENDER_ENDPOS")


    local sel_start, sel_end = reaper.GetSet_LoopTimeRange(false, false, 0, 0, false)
    if not sel_start then sel_start = 0.0 end
    if not sel_end or sel_end <= sel_start then
      sel_start = 0.0
      sel_end = length_sec
    else
      sel_end = sel_start + length_sec
    end


    setN("RENDER_BOUNDSFLAG", 2)
    setN("RENDER_STARTPOS", sel_start)
    setN("RENDER_ENDPOS", sel_end)
    setS("RENDER_FILE", outfile)
    if ext == "wav" then
      setS("RENDER_FORMAT", "wav")
    else
      setS("RENDER_FORMAT", "mp3")
    end


    reaper.Main_OnCommand(41824, 0)


    setS("RENDER_FILE", old_file)
    setS("RENDER_FORMAT", old_format)
    setN("RENDER_BOUNDSFLAG", old_bounds)
    setN("RENDER_STARTPOS", old_start)
    setN("RENDER_ENDPOS", old_end)

    
    if reaper.file_exists(outfile) then
      write_result({ SEQ = seq, STATUS = "ok", PATH = outfile, MESSAGE = "rendered" })

    else
      write_result({ SEQ = seq, STATUS = "error", MESSAGE = "render failed", PATH = outfile })
    end


  else
    result.STATUS = "error"; result.MESSAGE = "unknown CMD"
  end

  write_result(result)
  last_seq = seq
end

local function loop()
  process_once()
  reaper.defer(loop)
end

loop()