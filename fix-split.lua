-- Run by rex-ai-usage.lua after it opens the dashboard. Waits for the client to
-- size the new pane, then moves the border so the dashboard is args.rows tall.
--
-- Every pane loses the same frame to the client, so both panes satisfy
--   rows = fraction * window_rows - frame
-- and two panes' rows and fractions give window_rows and frame.

local args = rex.args
local STEP, LIMIT = 0.05, 3

local function measure(block_id)
  local size = rex.call("block.method", { session_id = rex.session_id, block_id = block_id, method = "size" })
  if type(size) ~= "table" then return nil end
  local client = size.owner
  if client == nil and type(size.desired) == "table" and size.desired[1] then
    client = size.desired[1].client_id
  end
  local rows = tonumber(size.rows)
  if client == nil or not rows or rows <= 0 then return nil end
  return { rows = rows, client = client, cell = tonumber(size.cell_height_px) }
end

local function find_rect(node, block_id)
  if type(node) ~= "table" then return nil end
  if node.block_id == block_id then return node.rect end
  if node.split then
    return find_rect(node.split.before, block_id) or find_rect(node.split.after, block_id)
  end
end

local function heights()
  local view = rex.call("session.view", { session_id = rex.session_id })
  if type(view) ~= "table" then return nil end
  local top, bottom
  for _, window in ipairs(view.windows or {}) do
    for _, layer in ipairs(window.layers or {}) do
      top = top or find_rect(layer.layout, args.top)
      bottom = bottom or find_rect(layer.layout, args.bottom)
    end
  end
  if type(top) ~= "table" or type(bottom) ~= "table" then return nil end
  return tonumber(top[4]), tonumber(bottom[4])
end

local function save_frame(client, px)
  local cache = {}
  local f = io.open(args.cache, "r")
  if f then
    local ok, decoded = pcall(rex.json.decode, f:read("*a"))
    f:close()
    if ok and type(decoded) == "table" then cache = decoded end
  end
  cache[client] = px
  rex.exec({ "mkdir", "-p", args.cache:match("^(.*)/[^/]*$") })
  f = io.open(args.cache, "w")
  if f then
    f:write(rex.json.encode(cache))
    f:close()
  end
end

local top_h, bottom_h = heights()
if not top_h or not bottom_h or top_h <= 0 or top_h - bottom_h < 0.2 then return end

-- A new pane reports a placeholder size until the client draws it, and the two
-- panes' sizes arrive separately, so read until they agree on a plausible frame.
local top, bottom, window_rows, frame
for _ = 1, LIMIT / STEP do
  rex.sleep(STEP)
  top, bottom = measure(args.top), measure(args.bottom)
  window_rows, frame = nil, nil
  if top and bottom and top.rows ~= args.top_rows then
    if bottom.rows <= 1 then break end
    window_rows = (top.rows - bottom.rows) / (top_h - bottom_h)
    frame = bottom_h * window_rows - bottom.rows
    if window_rows > 0 and frame >= 0 and frame <= window_rows / 4 then break end
    window_rows, frame = nil, nil
  end
end
if not (top and bottom) then return end

if window_rows then
  if bottom.cell and bottom.cell > 0 then save_frame(bottom.client, frame * bottom.cell) end
  if bottom.rows == args.rows then return end
elseif bottom.rows <= 1 then
  -- Squeezed to its minimum, so the frame is bigger than guessed by an unknown
  -- amount. Assume a generous one rather than leave the dashboard unusable.
  frame = 6
  window_rows = (top.rows + frame) / top_h
else
  return
end

local ratio = 1 - (args.rows + frame + 0.5) / window_rows
rex.call("session.resize_pane", {
  session_id = rex.session_id,
  direction = "vertical",
  before_block_id = args.top,
  after_block_id = args.bottom,
  ratio = math.min(0.97, math.max(0.5, ratio)),
})
