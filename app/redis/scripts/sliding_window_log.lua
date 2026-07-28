-- sliding_window_log.lua
-- Atomic sliding-window-log rate limiter using a Redis Sorted Set.
--
-- KEYS[1]  = rate limit key  (e.g. "rl:swl:192.168.1.1")
-- ARGV[1]  = current timestamp in milliseconds
-- ARGV[2]  = window size in milliseconds
-- ARGV[3]  = maximum allowed requests per window
-- ARGV[4]  = unique request ID (member for ZADD — prevents dedup)
--
-- Returns: { allowed (0|1), current_count }
--
-- ┌───────────────────────────────────────────────────────────────────┐
-- │ WHY THIS MUST BE A SINGLE LUA SCRIPT (the race condition)       │
-- │                                                                   │
-- │ If you split this into separate Python/Redis calls:               │
-- │                                                                   │
-- │   1. ZREMRANGEBYSCORE key 0 (now - window)                        │
-- │   2. count = ZCARD key                                            │
-- │   3. if count < limit: ZADD key now member                        │
-- │                                                                   │
-- │ Here's the exact race that breaks it:                             │
-- │                                                                   │
-- │   Time   │ Request A (app instance 1)  │ Request B (app instance 2)│
-- │   ──────┼─────────────────────────────┼────────────────────────────│
-- │   t=0   │ ZREMRANGEBYSCORE → ok       │                           │
-- │   t=1   │ ZCARD → returns 4           │ ZREMRANGEBYSCORE → ok     │
-- │   t=2   │                             │ ZCARD → returns 4         │
-- │   t=3   │ 4 < 5? yes → ZADD (allow!) │                           │
-- │   t=4   │                             │ 4 < 5? yes → ZADD (allow!)│
-- │                                                                   │
-- │ Both requests read count=4 BEFORE either writes.  Both conclude   │
-- │ "4 < 5, I'm allowed" and both add their timestamp.  The set now   │
-- │ has 6 entries — but the limit was 5.  The limit is violated.      │
-- │                                                                   │
-- │ This is a classic TOCTOU (time-of-check-to-time-of-use) bug.     │
-- │ It's impossible to fix with separate Redis calls because Redis    │
-- │ can interleave commands from different connections.                │
-- │                                                                   │
-- │ A Lua script runs atomically on the Redis server — no other       │
-- │ commands can execute between our ZCARD and ZADD.  The check-then- │
-- │ write becomes a single indivisible operation.                     │
-- └───────────────────────────────────────────────────────────────────┘

local key        = KEYS[1]
local now_ms     = tonumber(ARGV[1])
local window_ms  = tonumber(ARGV[2])
local limit      = tonumber(ARGV[3])
local request_id = ARGV[4]

-- Step 1: Remove all entries older than the current window
local window_start = now_ms - window_ms
redis.call("ZREMRANGEBYSCORE", key, "-inf", window_start)

-- Step 2: Count remaining entries
local current_count = redis.call("ZCARD", key)

-- Step 3: Decide
if current_count < limit then
    -- Under limit → allow, record this request
    redis.call("ZADD", key, now_ms, request_id)
    -- Set expiry so the key self-cleans if the client goes away
    redis.call("PEXPIRE", key, window_ms)
    return {1, current_count + 1}
else
    -- Over limit → deny
    return {0, current_count}
end
