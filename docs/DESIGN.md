# Architecture & Design Decisions

This document outlines the core architectural tradeoffs and decisions made during the construction of the API Rate Limiter.

## 1. Why Sliding Window Counter over Sliding Window Log?

The **Sliding Window Log** is mathematically perfect. It stores the exact timestamp of every request and prunes those outside the sliding window. However, this perfection comes at an unacceptable operational cost: memory and CPU usage scale linearly O(N) with the number of requests. An attacker spamming requests will force Redis to store massive sorted sets, potentially leading to Out-Of-Memory (OOM) crashes.

The **Sliding Window Counter** (our default) approximates the log by tracking the count of the previous window and interpolating it against the current window based on the elapsed time. 
- **The Tradeoff**: It assumes requests in the previous window were evenly distributed. If they were actually clustered at the very end of the window, we might temporarily over-admit traffic by a small margin.
- **The Payoff**: State is reduced to a constant O(1) space (two integers per client) and O(1) time complexity. For 99% of production APIs, saving gigabytes of Redis RAM is vastly more important than preventing 5 extra requests from slipping through during a highly specific burst pattern.

## 2. Redis + Lua: Solving the TOCTOU Race Condition

A naive distributed rate limiter performs three steps from the Python application:
1. `GET` the current count.
2. Check if the count < limit.
3. `INCR` the count if allowed.

This creates a severe **Time-Of-Check to Time-Of-Use (TOCTOU)** race condition. If 100 requests arrive concurrently, all 100 might execute Step 1 simultaneously. They all read `count = 0`, they all pass the check in Step 2, and they all increment in Step 3. A limit of 10 results in 100 allowed requests.

**The Solution**: Redis evaluates Lua scripts atomically. By moving the logic into a `redis.register_script()` call, Redis guarantees that once the script begins execution, no other Redis command will run until it finishes. The read, calculation, and write happen as a single indivisible operation.

## 3. The Business Decision: Fail-Open vs. Fail-Closed

If the Redis instance goes down or becomes unreachable, the rate limiting middleware cannot determine the client's budget. The middleware must choose between two degraded states, configured via `FAIL_OPEN`:

- **Fail-Open (`True`)**: The system allows all traffic through.
  - *When to use*: Public, read-heavy APIs where availability is the highest priority (e.g., a weather API or e-commerce catalog).
  - *Risk*: The underlying backend might get overwhelmed by a spike since the shield is down.
- **Fail-Closed (`False`)**: The system blocks all traffic (returning 503 Service Unavailable).
  - *When to use*: High-stakes transactional APIs (e.g., Stripe payment processing, expensive OpenAI LLM calls, mutating admin actions).
  - *Risk*: You protect the backend and your wallet, but you suffer total system downtime from the client's perspective.

This is a business decision regarding SLA priorities, not a strictly technical one.

## 4. Scaling to 1,000,000+ Distinct Clients

If this service were to scale to track 1 million concurrent clients (e.g., millions of IoT devices), the current architecture would face two bottlenecks: Redis memory limits and single-threaded CPU throughput.

**How we would adapt:**
1. **Sharding via Redis Cluster**: We would shard the keyspace across multiple Redis nodes. Because rate limit keys (e.g., `ratelimit:ip:192.168.1.1`) are completely independent, they shard perfectly via consistent hashing.
2. **Aggressive Key Expiry (TTL)**: We rely heavily on Redis `EXPIRE`. At 1M+ clients, zombie keys (clients who made one request and vanished) waste RAM. Every Lua script strictly sets a TTL equal to the window size, ensuring Redis eviction natively cleans up the memory without application-level cron jobs.
3. **Local In-Memory Caching (L1/L2)**: To reduce Redis network overhead, we could introduce an L1 cache in the Python middleware. If a client is aggressively over their limit (e.g. 50,000 requests per second when the limit is 10), we can cache the "denied" state in the local Python memory for 1 second, short-circuiting the request entirely before it even hits Redis.
