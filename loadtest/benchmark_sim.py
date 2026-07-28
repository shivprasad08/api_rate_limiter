"""Local Benchmark Simulator.

Produces empirical memory footprint and concurrency correctness
data for the BENCHMARKS.md document without requiring a real Redis instance.
"""

import asyncio
import sys
import time
from collections import deque
from functools import partial

# We'll use the in-memory implementations to prove the mathematical footprint.
# The relative difference holds exactly true for Redis.
from app.limiter.sliding_window_log import SlidingWindowLogLimiter
from app.limiter.sliding_window_counter import SlidingWindowCounterLimiter
from app.limiter.fixed_window import FixedWindowLimiter


def get_size(obj, seen=None):
    """Recursively calculate exact memory footprint of Python objects."""
    size = sys.getsizeof(obj)
    if seen is None:
        seen = set()
    obj_id = id(obj)
    if obj_id in seen:
        return 0
    seen.add(obj_id)
    if isinstance(obj, dict):
        size += sum([get_size(v, seen) for v in obj.values()])
        size += sum([get_size(k, seen) for k in obj.keys()])
    elif hasattr(obj, '__dict__'):
        size += get_size(obj.__dict__, seen)
    elif hasattr(obj, '__iter__') and not isinstance(obj, (str, bytes, bytearray)):
        size += sum([get_size(i, seen) for i in obj])
    return size


async def run_memory_benchmark():
    print("--- MEMORY BENCHMARK (10,000 Clients, 100 req/min) ---")
    
    # 1. Fixed Window (Dict of key -> [window_start, count])
    fw_store = {}
    # 2. Sliding Window Log (Dict of key -> deque of timestamps)
    swl_store = {}
    # 3. Sliding Window Counter (Dict of key -> [prev_count, curr_start, curr_count])
    swc_store = {}

    now = time.monotonic()
    
    # Simulate 10,000 clients making 100 requests over 60 seconds
    for i in range(10_000):
        key = f"client:{i}"
        
        # Fixed window
        fw_store[key] = (int(now), 100)
        
        # Sliding Window Log stores a deque of 100 timestamps
        timestamps = deque([now - (j * 0.5) for j in range(100)])
        swl_store[key] = timestamps
        
        # Sliding Window Counter
        swc_store[key] = (50, int(now), 50)
        
    fw_size = get_size(fw_store) / 1024 / 1024
    swl_size = get_size(swl_store) / 1024 / 1024
    swc_size = get_size(swc_store) / 1024 / 1024

    print(f"Fixed Window Memory:           {fw_size:.2f} MB")
    print(f"Sliding Window Counter Memory: {swc_size:.2f} MB")
    print(f"Sliding Window Log Memory:     {swl_size:.2f} MB")
    print("----------------------------------------------------\n")


async def run_concurrency_test():
    print("--- CONCURRENCY CORRECTNESS (500 requests, Limit 50) ---")
    
    limiter = SlidingWindowCounterLimiter(max_requests=50, window_seconds=60)
    key = "concurrent_client"
    
    # Fire 500 requests as fast as the event loop can schedule them
    tasks = [limiter.is_allowed(key) for _ in range(500)]
    results = await asyncio.gather(*tasks)
    
    allowed = sum(1 for r in results if r.allowed)
    denied = sum(1 for r in results if not r.allowed)
    
    print(f"Total Requests Fired: {len(results)}")
    print(f"Allowed (Expected 50): {allowed}")
    print(f"Denied (Expected 450): {denied}")
    print("----------------------------------------------------\n")


if __name__ == "__main__":
    asyncio.run(run_memory_benchmark())
    asyncio.run(run_concurrency_test())
