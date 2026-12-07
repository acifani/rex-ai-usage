local LABEL = "AI Usage"
local TERMINAL = "com.superlogical.terminal.shell"
local UI_ROWS = 3
-- Without a measurement, open generously; fix-split.lua shrinks it once drawn.
local FALLBACK_RATIO = 0.85
local GUESSED_FRAME_ROWS = 3
-- Measured as about 2.5 rows of 28 px on Rex for Windows; rounded up so a wrong
-- guess leaves the dashboard too tall, which fix-split.lua can measure and fix.
local GUESSED_FRAME_PX = 84

-- The checkout that holds this file, so setup() needs no path.
local function own_dir()
  local info = debug and debug.getinfo and debug.getinfo(1, "S")
  local source = info and info.source or ""
  source = source:gsub("^@", "")
  return source:match("^(/.*)/[^/]*$")
end
local CHECKOUT = own_dir()

local function fail(message)
  error(LABEL .. ": " .. message, 0)
end

local function call(method, args)
  local result, err = rex.call(method, args)
  if result == nil then fail(tostring(err)) end
  return result
end

local function terminal_blocks(node, flavors, found)
  if type(node) ~= "table" then return found end
  if node.block_id then
    local rect = node.rect
    if flavors[node.block_id] == TERMINAL and type(rect) == "table" and (tonumber(rect[4]) or 0) > 0 then
      found[#found + 1] = { block_id = node.block_id, height = tonumber(rect[4]) }
    end
  elseif node.split then
    terminal_blocks(node.split.before, flavors, found)
    terminal_blocks(node.split.after, flavors, found)
  end
  return found
end

-- A terminal's size as a client draws it, or nil while no client has sized it.
-- An unsized terminal reports a placeholder that says nothing about the window.
local function measure(session_id, block_id)
  local ok, size = pcall(rex.call, "block.method", {
    session_id = session_id,
    block_id = block_id,
    method = "size",
  })
  if not ok or type(size) ~= "table" then return nil end
  local client = size.owner
  if client == nil and type(size.desired) == "table" and size.desired[1] then
    client = size.desired[1].client_id
  end
  local rows, cell = tonumber(size.rows), tonumber(size.cell_height_px)
  if client == nil or not rows or rows <= 0 then return nil end
  return { rows = rows, client = client, cell = cell }
end

-- Each pane loses some height to the client's frame around it, a fixed number of
-- pixels per client. fix-split.lua measures it and saves it here for next time.
local function frame_cache_path()
  local base = os.getenv("XDG_CACHE_HOME")
  if not base or base == "" then base = (os.getenv("HOME") or "") .. "/.cache" end
  return base .. "/rex-ai-usage/frames.json"
end

local function frame_rows(size)
  local px
  local f = io.open(frame_cache_path(), "r")
  if f then
    local ok, cache = pcall(rex.json.decode, f:read("*a"))
    f:close()
    if ok and type(cache) == "table" then px = tonumber(cache[size.client]) end
  end
  if size.cell and size.cell > 0 then return (px or GUESSED_FRAME_PX) / size.cell end
  return GUESSED_FRAME_ROWS
end

-- The fraction of the window height above the dashboard, for a window that is
-- window_rows tall in terminal rows with frame rows lost around each pane. Half a
-- row of slack keeps rounding from costing the dashboard a row.
local function ratio_for(window_rows, frame)
  local ratio = 1 - (UI_ROWS + frame + 0.5) / window_rows
  return math.min(0.97, math.max(0.5, ratio))
end

-- new_split takes a fraction. Measure a terminal in the tiled layer to turn the
-- window height into rows, and start from the frame size known for its client.
local function plan_split(session_id, layer, block_id)
  if not (layer and layer.layout) then return { ratio = FALLBACK_RATIO } end
  local flavors = {}
  for _, block in ipairs(layer.blocks or {}) do
    if block.block_id then flavors[block.block_id] = block.flavor end
  end
  local candidates = terminal_blocks(layer.layout, flavors, {})
  local chosen = candidates[1]
  for _, candidate in ipairs(candidates) do
    if candidate.block_id == block_id then chosen = candidate break end
  end
  if not chosen then return { ratio = FALLBACK_RATIO } end

  local size = measure(session_id, chosen.block_id)
  if not size then return { ratio = FALLBACK_RATIO, reference = chosen.block_id } end
  local frame = frame_rows(size)
  local window_rows = (size.rows + frame) / chosen.height
  return { ratio = ratio_for(window_rows, frame), reference = chosen.block_id, rows = size.rows }
end

-- A client sizes the new pane only after the action returns, so a detached
-- script waits for that and moves the border if the guess was off.
local function fix_split_later(ctx, plan, new_block_id)
  if not (plan.reference and CHECKOUT and rex.exec and rex.exec.start) then return end
  local argv = { "rex" }
  if ctx.server then
    argv[#argv + 1] = "-S"
    argv[#argv + 1] = ctx.server
  end
  local args = rex.json.encode({
    top = plan.reference,
    bottom = new_block_id,
    top_rows = plan.rows,
    rows = UI_ROWS,
    cache = frame_cache_path(),
  })
  for _, arg in ipairs({ "do", "-s", ctx.session_id, CHECKOUT .. "/fix-split.lua", "--args", args }) do
    argv[#argv + 1] = arg
  end
  pcall(rex.exec.start, argv, { detach = true, stdout = false, stderr = false })
end

local function current_window(view, block_id)
  local active
  for _, window in ipairs(view.windows or {}) do
    if window.window_id == view.active_window_id then active = window end
    for _, layer in ipairs(window.layers or {}) do
      for _, block in ipairs(layer.blocks or {}) do
        if block.block_id == block_id then return window end
      end
    end
  end
  return active
end

local function open_dashboard(ctx, command, env)
  local session_id = ctx.session_id
  if not session_id then fail("no Rex session selected") end

  local view = call("session.view", { session_id = session_id })
  local window = current_window(view, ctx.block_id)
  if not window then fail("no Rex window selected") end

  local anchor_id, tiled
  for _, layer in ipairs(window.layers or {}) do
    for _, block in ipairs(layer.blocks or {}) do
      if block.flavor == TERMINAL and block.label == LABEL then
        call("session.focus_block", { session_id = session_id, block_id = block.block_id })
        return { block_id = block.block_id }
      end
    end
    if layer.kind == "tiled" and layer.layout then
      tiled = layer
      local root = layer.layout
      anchor_id = root.split and root.split.split_id or root.block_id
    end
  end
  if not anchor_id then fail("the window has no tiled pane") end
  local plan = plan_split(session_id, tiled, ctx.block_id)

  local result = call("session.new_split", {
    session_id = session_id,
    anchor_id = anchor_id,
    direction = "vertical",
    side = "after",
    ratio = plan.ratio,
    focus = true,
    idempotency_key = "ai_usage:" .. window.window_id .. ":" .. tostring(view.revision),
    layout = {
      block = {
        flavor = TERMINAL,
        label = LABEL,
        options = {
          command = command,
          env = env,
        },
      },
    },
  })
  local new_block_id = result.block_ids[1]
  fix_split_later(ctx, plan, new_block_id)
  return { block_id = new_block_id }
end

local KNOWN_OPTIONS = {
  path = true, python = true, refresh = true, providers = true,
  warn = true, critical = true, alerts = true, bell = true, env = true,
}
local KNOWN_PROVIDERS = { claude = true, codex = true, go = true }

local function is_number(value)
  return type(value) == "number" and value == value and value ~= math.huge and value ~= -math.huge
end

local function format_number(value)
  if value == math.floor(value) then return string.format("%d", value) end
  return string.format("%.14g", value)
end

local function validate(options)
  if options == nil then options = {} end
  if type(options) ~= "table" then fail("setup expects an options table") end
  for key in pairs(options) do
    if not KNOWN_OPTIONS[key] then fail("unknown option " .. tostring(key)) end
  end

  local path = options.path
  if path == nil then path = CHECKOUT end
  if type(path) ~= "string" or path:sub(1, 1) ~= "/" then
    fail("load rex-ai-usage.lua by its absolute path, or pass path = the checkout's absolute path")
  end
  path = path:gsub("/+$", "")
  if path == "" then fail("path must not be the filesystem root") end

  local python = options.python
  if python == nil then python = "python3" end
  if type(python) ~= "string" or python == "" then
    fail("python must be a non-empty command name or absolute path")
  end

  local refresh = options.refresh
  if refresh == nil then refresh = 300 end
  if not is_number(refresh) or refresh ~= math.floor(refresh) or refresh < 30 or refresh > 86400 then
    fail("refresh must be an integer from 30 to 86400")
  end

  local providers = options.providers
  if providers ~= nil and (type(providers) ~= "table" or #providers == 0) then
    fail("providers must be a non-empty list of claude, codex, go")
  end
  local count, seen = 0, {}
  for _ in pairs(providers or {}) do count = count + 1 end
  if providers and count ~= #providers then fail("providers must be a list of names") end
  for _, name in ipairs(providers or {}) do
    if type(name) ~= "string" or not KNOWN_PROVIDERS[name] then
      fail("providers may only contain claude, codex, go")
    end
    if seen[name] then fail("providers lists " .. name .. " more than once") end
    seen[name] = true
  end

  local warn, critical = options.warn, options.critical
  if warn == nil then warn = 75 end
  if critical == nil then critical = 90 end
  if not is_number(warn) or not is_number(critical) or warn <= 0 or warn >= critical or critical > 100 then
    fail("warn and critical must be numbers with 0 < warn < critical <= 100")
  end

  local alerts, bell = options.alerts, options.bell
  if alerts == nil then alerts = true end
  if bell == nil then bell = true end
  if type(alerts) ~= "boolean" then fail("alerts must be true or false") end
  if type(bell) ~= "boolean" then fail("bell must be true or false") end

  local extra_env = options.env
  if extra_env == nil then extra_env = {} end
  if type(extra_env) ~= "table" then fail("env must be a table of names to string values") end
  local env = {}
  for name, value in pairs(extra_env) do
    if type(name) ~= "string" or not name:match("^[A-Za-z_][A-Za-z0-9_]*$") then
      fail("env names must match [A-Za-z_][A-Za-z0-9_]*, got " .. tostring(name))
    end
    if name == "PYTHONPATH" then fail("env can't set PYTHONPATH; the plugin sets it") end
    if type(value) ~= "string" then fail("env." .. name .. " must be a string") end
    env[name] = value
  end
  env.PYTHONPATH = path .. "/src"

  local command = {
    python, "-m", "rex_ai_usage",
    "--refresh", format_number(refresh),
    "--warn", format_number(warn),
    "--critical", format_number(critical),
  }
  if providers then
    command[#command + 1] = "--providers"
    command[#command + 1] = table.concat(providers, ",")
  end
  if not alerts then command[#command + 1] = "--no-alerts" end
  if not bell then command[#command + 1] = "--no-bell" end
  return command, env
end

local M = {}

function M.setup(options)
  local command, env = validate(options)
  rex.action{
    name = "ai_usage",
    title = LABEL,
    description = "Show subscription limits for Claude, Codex, and OpenCode Go.",
    category = "AI",
    keywords = "quota limits claude codex opencode",
    run = function(ctx)
      return open_dashboard(ctx, command, env)
    end,
  }
end

return M
