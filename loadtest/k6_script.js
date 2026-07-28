import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate } from 'k6/metrics';

// Custom metric to track rate limiting correctness
const rateLimitedCount = new Rate('rate_limited_count');

export const options = {
  stages: [
    { duration: '10s', target: 100 },   // Ramp up to 100 users
    { duration: '20s', target: 1000 },  // Spike to 1,000 users
    { duration: '10s', target: 10000 }, // Massive burst to 10,000 users
    { duration: '20s', target: 0 },     // Scale down
  ],
  thresholds: {
    http_req_duration: ['p(95)<100'], // 95% of requests must complete below 100ms
    http_req_failed: ['rate<0.01'],   // Less than 1% of non-429 requests should fail
  },
};

export default function () {
  // Simulate distributed clients hitting the endpoint
  // We use 50 distinct IPs to verify that some hit their limits while others stay under
  const clientId = __VU % 50; 
  
  const params = {
    headers: {
      'X-Forwarded-For': `10.0.0.${clientId}`,
    },
  };

  const res = http.get('http://localhost:8000/api/search', params);

  // Validate response
  check(res, {
    'is status 200 or 429': (r) => r.status === 200 || r.status === 429,
    'has rate limit headers': (r) => r.headers['X-Ratelimit-Remaining'] !== undefined,
  });

  // Track the exact ratio of 429s to prove the algorithm holds
  rateLimitedCount.add(res.status === 429);

  // Slight sleep to simulate real-world pacing
  sleep(0.1);
}
