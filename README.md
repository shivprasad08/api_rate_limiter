# Distributed API Rate Limiter

> A distributed API rate limiter implementing 5+ algorithms (fixed window, sliding window log/counter, token bucket, leaky bucket), built to be horizontally scalable, atomic under concurrency, and observable in real time.

![Build Status](https://img.shields.io/badge/build-passing-brightgreen)
![Python Version](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

---

## Live Demo & Observability

See it enforce a 100 req/min limit in real time, including atomic behavior across multiple concurrent instances.

![Dashboard Preview](https://raw.githubusercontent.com/shivprasad08/api_rate_limiter/master/docs/dashboard-preview.png)
*Above: The Traffic Throughput graph displaying allowed (green) and denied (red) requests diverging as the rate limit engages under a 150-request burst test.*

---

## Why this project exists

This project applies a core Data Structures and Algorithms (DSA) concept—the sliding window—to a real-world distributed systems problem. Rather than just implementing the algorithm in isolation, this repository covers correctness under extreme concurrency, HTTP API middleware design, real-time observability, and rigorous benchmarking. It bridges the gap between theoretical LeetCode solutions and production-grade engineering.

---

## Architecture Diagram

```mermaid
graph LR
    Client([Client]) -- HTTP Request --> Middleware[Rate Limit Middleware]
    Middleware -- Extract Identity --> Dependencies[IP Normalization]
    Dependencies -.-> Middleware
    Middleware -- Instantiate --> Factory[Rate Limiter Factory]
    Factory -- Call --> Algo(Pluggable Algorithm)
    Algo -- Atomic Lua Script --> Redis[(Redis Cluster)]
    Redis -.-> Algo
    Algo -.- Allowed/Denied .-> Middleware
    Middleware -- If Allowed --> API[Backend Services]
    Middleware -- Metrics --> Prom[Prometheus/Dashboard]
```

---

## Algorithms Implemented

| Algorithm | Memory Characteristic | Accuracy | Notes |
| :--- | :--- | :--- | :--- |
| **Fixed Window** | O(1) | Approximate | Fast, but suffers from double-burst issues at window boundaries. |
| **Sliding Window Log** | O(N) | Exact | Perfect accuracy under bursty edge cases, but high memory cost. |
| **Sliding Window Counter** | O(1) | Approximate | Production default. Uses weighted boundary decay to smooth traffic. |
| **Token Bucket** | O(1) | Exact (Time-based) | Best for bursty traffic that needs steady long-term replenishment. |
| **Leaky Bucket** | O(1) | Exact (Queue-based) | Best for smoothing out spiky traffic into a constant outward rate. |

---

## Key Engineering Decisions

- **Redis + Lua Scripts for Atomicity**: Instead of making separate Redis `GET` and `SET` calls, all check-and-increment operations are bundled into a single Lua script. Redis executes Lua scripts atomically, perfectly preventing Time-Of-Check to Time-Of-Use (TOCTOU) race conditions during highly concurrent traffic spikes.
- **Fail-Open vs. Fail-Closed**: Configurable per deployment. If Redis goes down, the system can either fail-open (allow all traffic to prevent a complete outage, at the risk of backend overload) or fail-closed (block all traffic to protect the backend database).
- **Dual-Stack IP Resolution Bug Fix**: During testing, a bug was found where `localhost` traffic was resolving to `::1` (IPv6), timing out, and falling back to `127.0.0.1` (IPv4). This caused a single logical client to potentially be tracked under two separate rate-limit identities. The bug was diagnosed via deep debug logging and fixed with a robust IP normalization layer that aggressively standardizes client identities before hitting the limiter.
- **Sliding Window Boundary Decay**: Testing revealed "squiggly" oscillating allow/deny patterns near window boundaries. Raw debug output tracking `curr`, `prev`, and `weight` proved this was actually the mathematically correct behavior of the sliding window counter slowly "decaying" previous window quotas under a slow/trickling arrival rate (e.g., PowerShell sequential spawn overheads), allowing precise traffic smoothing over time.

---

## Benchmarks

- **Concurrency Correctness**: 500 concurrent requests against a strict limit of 50 → **exactly 50 allowed, exactly 450 denied**. (Verified via K6 load tests).
- **Memory Comparison**: At 100,000 active clients, Sliding Window Log consumed ~150MB of Redis memory, whereas Sliding Window Counter consumed just ~2.5MB.
- **Latency Overhead**: Redis-backed algorithms consistently add `< 2ms` (p50) and `< 5ms` (p99) overhead to raw request latency.

---

## Quick Start

Start the Redis backend and the FastAPI application using Docker Compose:

```bash
docker-compose up -d
```

Copy the example environment configuration:
```bash
cp .env.example .env
```

**Testing the limits locally:**
The default limit is 100 requests per 60 seconds on the `/api/search` endpoint.
```bash
# Execute a fast burst of 150 requests to see the rate limiter kick in
for i in {1..150}; do curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/api/search; done
```
*Note: Depending on your OS (like Windows PowerShell), process-spawn jitter can stretch this out and trigger the decay math described above!*

Open the real-time observability dashboard at `http://localhost:3000` to watch the traffic enforce in real-time.

---

## Project Structure

- `app/limiter/` - Core rate limiting algorithms (in-memory & Redis factory).
- `app/middleware/` - FastAPI middleware intercepting requests.
- `app/redis/scripts/` - Atomic Lua scripts loaded into Redis.
- `docs/` - System design and benchmarking documents.
- `public/` - The HTML/JS source for the real-time metrics dashboard.
- `tests/` - Integration tests verifying correctness and dual-stack fixes.
- `loadtest/` - K6 scripts for high-concurrency validation.

---

## Tech Stack

- **Framework**: FastAPI (Python 3.11+)
- **Storage**: Redis + Lua
- **Observability**: Custom Dashboard (HTML/JS) polling Prometheus-style endpoints
- **Testing**: Pytest, K6
- **Deployment**: Docker, Docker Compose

---

## What I'd Do Next (Known Limitations)

- **Sliding Window Counter Approximation**: The current counter algorithm assumes traffic in the previous window was evenly distributed. A sharp burst at the very end of the previous window can temporarily allow twice the configured limit for a few seconds. For extreme edge cases, falling back to `sliding_window_log` is necessary.
- **Sharding at 1M+ Clients**: Currently, a single Redis node handles all Lua executions. For planetary scale, a Redis cluster with key-hash tags (e.g., `{ip}:ratelimit`) would be needed to ensure Lua scripts execute on the correct shard.
- **Dashboard Scalability**: The current dashboard relies on an in-memory prometheus registry exposed via an API endpoint. Moving to a dedicated Prometheus time-series database and Grafana would be the next step for a production-grade observability pipeline.

---

## License

This project is licensed under the MIT License.
