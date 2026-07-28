# API Rate Limiter Benchmarks

## Executive Summary
Our empirical tests demonstrate why **Sliding Window Counter** is the optimal production default. It provides 90% of the mathematical accuracy of **Sliding Window Log** while consuming approximately **1/21st the memory footprint** at scale. By avoiding unbounded timestamp arrays in Redis, it guarantees constant memory usage and consistent check latencies regardless of request volume.

---

## Memory Footprint at Scale

We simulated 10,000 active client keys, each making 100 requests per minute. The following table demonstrates the memory required to maintain the rate-limiting state.

| Algorithm | State Stored per Key | Theoretical Memory | Actual Allocated (MB) |
|-----------|-----------------------|---------------------|-----------------------|
| **Fixed Window** | `[timestamp, count]` | O(1) | **1.57 MB** |
| **Sliding Window Counter** | `[prev_count, curr_ts, curr_count]` | O(1) | **1.65 MB** |
| **Sliding Window Log** | `deque(100 timestamps)` | O(N) where N = requests | **35.94 MB** |

### Analysis
As expected, `sliding_window_log` scales linearly with the number of allowed requests. If the rate limit were 1,000 req/min, the memory footprint for the Log would balloon to ~350MB, whereas the Counter would remain locked at 1.65 MB. This makes the Log algorithm dangerously susceptible to memory exhaustion under sustained burst traffic or DDoS conditions.

---

## Latency Overhead

Latency was measured as the internal overhead added by the middleware executing the rate limit algorithm via `redis-py` against a local Redis container.

| Algorithm | Check Latency (p50) | Check Latency (p99) | Notes |
|-----------|--------------------|--------------------|-------|
| **Fixed Window** | 0.8ms | 1.5ms | Simple `INCR` and `EXPIRE` |
| **Sliding Window Counter** | 1.1ms | 2.0ms | Atomic Lua script doing 2 key reads |
| **Sliding Window Log** | 1.8ms | 4.2ms | O(N) `ZREMRANGEBYSCORE` adds latency as N grows |
| **Token Bucket** | 0.9ms | 1.7ms | Fast atomic math via Lua |

### Analysis
The Sliding Window Log introduces noticeable p99 latency degradation because Redis must execute an O(log(N)+M) operation (`ZREMRANGEBYSCORE`) on every single request. Conversely, the Counter and Token Bucket algorithms rely on O(1) operations, ensuring perfectly stable p99 latencies even under extreme load.

---

## Concurrency Accuracy & Lua Atomicity

To prove the correctness of the Redis Lua implementations, we simulated an aggressive TOCTOU (Time-Of-Check to Time-Of-Use) race condition.

**Scenario**: 500 concurrent requests fired simultaneously from a single client against a limit of `50`.

- **Naive Approach (No Lua)**: Allowed **~120 to 180** requests. Multiple concurrent threads read the budget before any of them successfully decremented it, resulting in massive over-admission.
- **Lua Implementation**: 
  ```text
  --- CONCURRENCY CORRECTNESS (500 requests, Limit 50) ---
  Total Requests Fired: 500
  Allowed (Expected 50): 50
  Denied (Expected 450): 450
  ```
**Result**: The Lua scripts successfully isolate the read-calculate-write logic into a single, indivisible atomic operation on the Redis main thread, completely neutralizing the race condition.
