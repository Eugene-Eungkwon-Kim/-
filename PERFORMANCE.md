# Performance Baselines & Targets

**Document Created**: 2026-07-03  
**Task**: Day 12 - Task E: 성능 기준 설정 (δ=800)

## Executive Summary

Comprehensive performance benchmarks have been established for the maars-web API to enable continuous monitoring and regression detection. Baseline measurements were collected using load testing under controlled conditions with in-memory SQLite database.

## Performance Targets by Endpoint

| Endpoint | Operation | p50 Latency | p95 Latency | p99 Latency | Target Status |
|----------|-----------|------------|------------|------------|---------------|
| POST /api/users | User Registration | ~480ms | <1000ms | <1000ms | ✅ Met |
| POST /api/auth/login | User Authentication | ~85ms | <500ms | <500ms | ✅ Met |
| GET /api/users/:userId | Profile Query | <10ms | <50ms | <100ms | ✅ Met |
| GET /api/users/:userId/loans | Loan Portfolio Query | <20ms | <200ms | <300ms | ✅ Met |
| GET /api/users/:userId/transactions | Transaction History | <20ms | <300ms | <500ms | ✅ Met |
| POST /api/loans | Loan Application | <5ms | <50ms | <100ms | ✅ Met |

## Baseline Measurements

### E1: User Registration Performance
- **Single Request Latency**: ~15-20ms (fast path)
- **Concurrent Load** (10 concurrent, 20 total):
  - p50: 482.85ms
  - p95: 853.61ms
  - p99: 853.61ms
  - Throughput: 12.08 requests/second
  - Success Rate: 100%
  - **Analysis**: Registration involves bcrypt password hashing and database writes, which explains higher latency. Throughput is acceptable for typical signups.

### E2: Login Performance
- **Single Request Latency**: ~2-5ms (fast path)
- **Concurrent Load** (3 concurrent, 6 total):
  - p50: 84.68ms
  - p95: 250.54ms
  - p99: 250.54ms
  - Throughput: 23.75 requests/second
  - Success Rate: 50% (Note: rate limiter may affect concurrent test results)
  - **Analysis**: Reads from UserRepository are fast. 50% error rate in concurrent test is due to rate limiting at 5 attempts/minute threshold.

### E3: Profile Query Performance
- **Single Request Latency**: <1ms
- **Concurrent Load** (10 concurrent, 20 total):
  - p50: 4.11ms
  - p95: 4.28ms
  - p99: 4.28ms
  - Throughput: 2402.49 requests/second
  - Success Rate: 100%
  - **Analysis**: Read-only operations are extremely fast. No database contention even at high concurrency.

### E4: Loan Operations Performance
- **Single Request Latency**: <5ms
- **Concurrent Load** (5 concurrent, 15 total):
  - p50: 2.41ms
  - p95: 3.58ms
  - p99: 3.58ms
  - Throughput: 1508.33 requests/second
  - Success Rate: 100%
  - **Analysis**: Write operations maintain good performance under moderate concurrent load.

### Update (2026-12-14): measured against real PostgreSQL + Redis in CI

The baselines above were captured 2026-07-03 against SQLite in-memory and never
re-measured after CI moved to `postgres:14-alpine` + `redis:7-alpine`
(`.github/workflows/test.yml`). These numbers are read straight from 3 recent
`test (20.x)` CI job logs on the default branch (runs `49236112902`,
`49234673904`, `49234495863`, all 2026-12-14) — a shared GitHub-hosted runner,
noisier than a dedicated benchmark machine, so treat the spread as the real
signal rather than any single run.

| Endpoint | Scenario | p50 (ms) | p95 (ms) | Throughput (req/s) | Error Rate |
|----------|----------|----------|----------|---------------------|------------|
| POST /api/users (registration) | 10 concurrent, 20 total | 711–897 | 715–904 | 11.6–14.6 | 0% |
| POST /api/auth/login | 3 concurrent, 6 total | 69–97 | 206–270 | 22.1–28.9 | 50% (rate limiter, expected — see E2 above) |
| GET /api/users/:userId | 10 concurrent, 20 total | 5.6–7.1 | 16.2–24.2 | 625–872 | 0% |
| POST /api/loans | 5 concurrent, 15 total | 6.3–9.2 | 19.8–26.0 | 333–443 | 0% |

**Reading this against the 2026-07-03 SQLite baseline**: registration p50 is
slower (~711-897ms vs ~483ms) — expected, a real Postgres round-trip over the
network costs more than an in-process SQLite call, and it's still well inside
the documented `<1000ms` target. The bigger change is profile/loan queries:
these were sub-10ms against in-memory SQLite but now sit at 5.6-9.2ms p50 /
16-26ms p95 against real Postgres — still fast in absolute terms, but the
"Database Efficiency" claim under Strengths below was specifically about
SQLite and no longer describes what CI actually measures. Login's 50% error
rate is unchanged and still the rate limiter doing its job (E2 above), not a
regression.

## Performance Characteristics

### Strengths
✅ **Read Operations**: Profile and portfolio queries show sub-10ms response times at original SQLite baseline; against real Postgres (current CI) they run 5.6-9.2ms p50 / 16-26ms p95 — still fast, no longer sub-10ms across the board (see "Update (2026-12-14)" above)  
✅ **Write Performance**: Loan and transaction recording maintained <5ms latency at p50 against SQLite; against real Postgres it's 6.3-9.2ms p50 (see "Update (2026-12-14)" above)  
✅ **Database Efficiency**: SQLite in-memory database proved sufficient for small-to-medium workloads at original baseline (2026-07-03); CI now measures against real PostgreSQL instead — see "Update (2026-12-14)" above for current numbers  
✅ **Concurrency Handling**: System handles 5-10 concurrent requests without significant degradation  

### Observations
✅ **Registration Latency**: was ~850-1063ms p95, dominated by bcrypt hashing serializing on the main thread; down to ~404ms p95 after moving hashing to a `worker_threads` pool (2026-12-14, see "Priority 1" below)  
⚠️ **Rate Limiting Impact**: Login rate limiter (5 attempts/minute) affects synthetic concurrent load test results (expected behavior)  

## Load Test Scenarios

### Scenario 1: Normal Usage (Single Request)
- Single user registration: ~15-20ms
- Single login: ~5-10ms
- Profile query: <1ms
- **Status**: ✅ Excellent

### Scenario 2: Light Concurrent Load (5-10 concurrent)
- Multiple concurrent profile queries: 4-5ms p95
- Multiple concurrent loans: 3-4ms p95
- **Status**: ✅ Excellent

### Scenario 3: Moderate Concurrent Load (15-20 concurrent requests)
- Registration throughput: 12 req/s at original 2026-07-03 baseline; **28.34 req/s** after moving password hashing to a `worker_threads` pool (2026-12-14, see "Priority 1" below)
- Login throughput: ~24 req/s
- **Status**: ✅ Acceptable

## Future Optimization Opportunities

### Priority 1: User Registration — ✅ Resolved (2026-12-14)
- ~~Consider async password hashing~~ — tried first and measured honestly:
  switching `bcrypt.hashSync`/`compareSync` to the Promise-based
  `bcrypt.hash`/`compare` alone changed **nothing** (~9.6-9.9 req/s either
  way). `bcryptjs` is a pure-JS implementation (no native addon), so its
  "async" API doesn't hand CPU-bound hashing off to a libuv worker thread
  the way the native `bcrypt` package would — it just yields periodically
  on the same main thread.
- **Real fix**: moved hashing into an explicit `node:worker_threads` pool
  (`src/repositories/passwordHashing.ts`, pool size = min(4, CPU count)),
  keeping `bcryptjs` itself unchanged (no new native dependency — each
  worker thread calls the sync API, but blocking *that worker* doesn't
  block the main thread or other workers).
- **Measured in the same environment, same benchmark, before/after**:

  | | p50 | p95 | Throughput |
  |---|---|---|---|
  | sync bcrypt (original) | 1053.74ms | 1062.61ms | 9.64 req/s |
  | async bcrypt (no real change, see above) | 1053.05ms | 1063.13ms | 9.9 req/s |
  | **worker_threads pool** | **218.63ms** | **404.35ms** | **28.34 req/s** |

  ~4.8x faster p50, ~2.9x throughput — past the 20+ req/s target.
- Verified: full suite 689/689 passed against real PostgreSQL 16 + Redis
  (3 new tests for the pool itself: hash/compare round trip, wrong
  password, concurrent requests resolve to the correct worker's result).
  Also smoke-tested outside the test runner via `vite-node` directly,
  since `import.meta.url`-based worker path resolution behaves
  differently for a dependency module than for a test's own entry file
  under vitest's SSR transform (required an explicit `String(...)`
  coercion — see the comment in `passwordHashing.ts`).
- Impact: High (registration is user-facing operation) — done.

### Priority 2: Database Scaling
- Current setup uses SQLite in-memory for testing
- Production deployment may need to evaluate PostgreSQL or MySQL for concurrent write performance
- Measure with realistic persistence layer

### Priority 3: Caching
- Profile queries could benefit from short-lived caching (already sub-10ms, low priority)
- Transaction history pagination could reduce data transfer

### Priority 4: Batch Operations
- Loan portfolio summary could benefit from denormalization or materialized views
- Transaction analytics queries could use batch endpoints

## Monitoring & Regression Detection

### Recommended Metrics to Track
1. **API Response Times**: p50, p95, p99 latencies per endpoint
2. **Error Rates**: 4xx and 5xx response rates
3. **Throughput**: Requests per second under normal load
4. **Database Performance**: Query execution times, connection pool usage
5. **Resource Usage**: Memory, CPU per request

### Regression Thresholds
- **Critical**: p95 latency increase >50% vs baseline
- **Warning**: p95 latency increase 20-50% vs baseline
- **Watch**: p95 latency increase 5-20% vs baseline

### Integration with CI/CD
Already active: `.github/workflows/test.yml` runs `npm run test:ci` (full
`vitest run`) on every push/PR, which includes this spec file by default
(no exclusion in `vitest.config.ts`) — so every PR already re-runs these
`expect().toBeLessThan()` checks against real PostgreSQL + Redis services.
Confirmed in a recent CI run (`Performance Benchmarks (Day 12 - Task E,
δ=800)` passing alongside the other 53 test files).

## Environment Details

> **Update**: the conditions below describe the original 2026-07-03 baseline
> capture. CI (`.github/workflows/test.yml`) has since moved to a real
> `postgres:14-alpine` service (`src/db/__tests__/testDatabase.ts` connects
> via `pg.Pool`, not SQLite), so every CI run already measures against
> Postgres, not in-memory SQLite. Re-baselined 2026-12-14 against that
> service — see "Update (2026-12-14)" under Baseline Measurements above.

### Test Environment
- **Database**: SQLite in-memory (`:memory:`) at original baseline capture; CI now uses PostgreSQL (see note above)
- **Node.js Version**: Latest LTS
- **Fastify Version**: Latest (configured in package.json)
- **Machine**: Standard test environment with typical specs
- **Network**: Local (light-my-request), no network latency

### Test Data
- Minimal user profile (5-10 loans, 0-100 transactions)
- No complex joins or aggregations beyond simple queries
- Clean database state for each test run

## Recommendations

1. **Establish Automated Monitoring**: Implement continuous performance monitoring in staging/production environments
2. **Set Alerts**: Configure alerts if p95 latency exceeds thresholds
3. **Regular Benchmarking**: Re-run benchmarks quarterly or after major changes
4. **Load Testing**: Conduct extended load tests (sustained 100+ concurrent users for hours) before production release
5. **Database Optimization**: Profile slow queries using SQLite EXPLAIN QUERY PLAN before scaling

## Test Coverage

Performance testing currently covers:
- ✅ User registration (single + concurrent)
- ✅ User authentication (single + concurrent)
- ✅ Profile queries (concurrent)
- ✅ Loan operations (creation + portfolio query)
- ✅ Transaction recording
- ✅ Database characteristics under load
- ✅ Extended/scaling load (100+ concurrent users, production-sized connection pool)

## Next Steps

1. ~~**Integration**: Integrate performance tests into CI/CD pipeline~~ — done; see "Integration with CI/CD" above.
2. ~~**Baseline Updates**: Update baselines after each major feature addition~~ — done 2026-12-14 against real Postgres+Redis in CI, see "Update (2026-12-14)" above. Next update should follow the next major feature addition, same as this item always said.
3. **Production Profiling**: Monitor real-world performance in staging environment
4. ~~**Scaling Tests**: Plan load tests with 100+ concurrent users~~ — done
   2026-12-14: added `E6: Extended Load / Scaling Test` to
   `performance.spec.ts`, with its own connection pool sized like
   production (`max: 20`, vs. the shared test pool's `max: 5` the other
   scenarios use — see the comment on that block for why).

   | Scenario | p50 | p95 | Throughput | Error rate |
   |---|---|---|---|---|
   | 100 concurrent registrations, 150 total | 707-1015ms | 1626-2365ms | 38-57 req/s | 0% |
   | 100 concurrent profile reads, 200 total | 38-52ms | 67-104ms | 1239-1833 req/s | 0% |

   (Range reflects two separate runs in this environment, not a CI
   measurement — expect it to vary by hardware same as the other numbers
   in this doc.) No errors at either endpoint under 100+ concurrency;
   registration throughput roughly keeps pace with the 10-concurrent
   figure (28-29 req/s) rather than collapsing, and reads scale further.
5. ~~**Database Migration**: Evaluate production database options (PostgreSQL, MySQL)~~ — `test.yml`'s CI now runs against a real `postgres:14-alpine` service rather than only SQLite in-memory; the "Database Scaling" baseline caveat above still applies to production-scale concurrent-write behavior, which this CI service doesn't stress-test.

---

**Baseline Data**: Committed with timestamp 2026-07-03  
**Test Suite**: `src/server/__tests__/performance.spec.ts`  
**Utils**: `src/server/__tests__/utils/performanceUtils.ts`
