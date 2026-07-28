-- sliding_window_counter.lua
-- Atomic sliding-window-counter rate limiter.
--
-- Same weighted-two-window approximation as the in-memory version,
-- but using Redis INCR + PEXPIRE for current/previous window counters.
-- All reads and writes happen inside this script so the entire
-- check-increment is atomic (see sliding_window_log.lua for the
-- race condition explanation — the same TOCTOU applies here).
--
-- KEYS[1]  = base rate limit key  (e.g. "rl:swc:192.168.1.1")
-- ARGV[1]  = current timestamp in milliseconds
-- ARGV[2]  = window size in milliseconds
-- ARGV[3]  = maximum allowed requests per window
--
-- Returns: { allowed (0|1), estimated_count }

local base_key  = KEYS[1]
local now_ms    = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit     = tonumber(ARGV[3])

-- Determine current and previous window boundaries
local current_window  = math.floor(now_ms / window_ms) * window_ms
local previous_window = current_window - window_ms

local curr_key = base_key .. ":" .. current_window
local prev_key = base_key .. ":" .. previous_window

-- Read counters (GET returns false/nil for missing keys)
local prev_count = tonumber(redis.call("GET", prev_key) or "0")
local curr_count = tonumber(redis.call("GET", curr_key) or "0")

-- Weighted estimate: how much of the previous window overlaps
local elapsed_in_window = now_ms - current_window
local weight = 1 - (elapsed_in_window / window_ms)
local estimated = prev_count * weight + curr_count

if estimated < limit then
    -- Under limit → allow, atomically increment current window counter
    redis.call("INCR", curr_key)
    -- Expire after 2× window so both current and previous keys clean up
    redis.call("PEXPIRE", curr_key, window_ms * 2)
    return {1, math.floor(estimated + 1), curr_count, prev_count, tostring(weight)}
else
    -- Over limit → deny
    return {0, math.floor(estimated), curr_count, prev_count, tostring(weight)}
end
