-- token_bucket.lua
-- Atomic token-bucket rate limiter using a Redis Hash.
--
-- Each client's bucket is stored as a hash with two fields:
--   tokens      – current number of tokens (float, stored as string)
--   last_refill – last refill timestamp in milliseconds
--
-- On each request the script:
--   1. Reads the current bucket state
--   2. Computes tokens to add based on elapsed time since last refill
--   3. Caps tokens at the bucket capacity
--   4. Attempts to consume one token
-- All inside one atomic script — the read-modify-write cannot be
-- interleaved by another connection (same TOCTOU issue as the
-- sliding window scripts).
--
-- KEYS[1]  = rate limit key  (e.g. "rl:tb:192.168.1.1")
-- ARGV[1]  = current timestamp in milliseconds
-- ARGV[2]  = bucket capacity  (max tokens)
-- ARGV[3]  = refill rate      (tokens per second)
--
-- Returns: { allowed (0|1), remaining_tokens (integer) }

local key         = KEYS[1]
local now_ms      = tonumber(ARGV[1])
local capacity    = tonumber(ARGV[2])
local refill_rate = tonumber(ARGV[3])  -- tokens per second

-- Read current state
local bucket = redis.call("HMGET", key, "tokens", "last_refill")
local tokens      = tonumber(bucket[1])
local last_refill = tonumber(bucket[2])

if tokens == nil then
    -- First request: initialise with a full bucket
    tokens = capacity
    last_refill = now_ms
end

-- Refill: add tokens based on elapsed time, cap at capacity
local elapsed_ms = math.max(now_ms - last_refill, 0)
local new_tokens = elapsed_ms * refill_rate / 1000.0
tokens = math.min(capacity, tokens + new_tokens)
last_refill = now_ms

if tokens >= 1 then
    -- Consume one token
    tokens = tokens - 1
    redis.call("HMSET", key, "tokens", tokens, "last_refill", last_refill)
    -- TTL: enough time for a full refill + 60s buffer
    local ttl_ms = math.ceil(capacity / refill_rate * 1000) + 60000
    redis.call("PEXPIRE", key, ttl_ms)
    return {1, math.floor(tokens)}
else
    -- Not enough tokens — deny
    redis.call("HMSET", key, "tokens", tokens, "last_refill", last_refill)
    local ttl_ms = math.ceil(capacity / refill_rate * 1000) + 60000
    redis.call("PEXPIRE", key, ttl_ms)
    return {0, 0}
end
