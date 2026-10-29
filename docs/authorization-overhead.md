# W5.4 authorization guard overhead

The Python `portauth_chain.authorization.authorize()` guard satisfies the
**maximum <= 50 ms** criterion in this recorded run: 100 measured calls for each
of the single-credential and four-link delegated-chain paths.
These are **stub-based Python guard measurements**, not live PortAuth verification,
network latency, Odoo ingress, or end-to-end procurement performance.

## Recorded results

Run on 2026-10-27 at 23:03:54 UTC (18:03:54 America/Chicago), with 20 unrecorded
warm-up calls per path. All measured calls returned the expected stub allow result.

| Path | Calls | Average ms | Median ms | p95 ms | Maximum ms | Minimum ms | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Single credential | 100 | 0.044202 | 0.037000 | 0.083200 | 0.163000 | 0.033200 | PASS |
| Delegated chain (4 links) | 100 | 0.055992 | 0.049500 | 0.094600 | 0.133700 | 0.044200 | PASS |

Machine-readable environment, statistics, and all 200 raw timing samples are in
[`authorization-overhead-results.json`](authorization-overhead-results.json).
The recorded source revision is the pre-benchmark HEAD; the four W5.4 files were
uncommitted when the measurements were made.

Environment: Windows 11 build 22631, AMD64, Intel64 Family 6 Model 154 Stepping 4,
12 logical CPUs, CPython 3.14.0 (64 bit, MSC v.1944), project virtual environment.
`perf_counter_ns()` uses `QueryPerformanceCounter()`, a monotonic timer with
reported resolution 100 ns. Scheduling, power management, and background load
are uncontrolled; results are evidence for this machine/run, not a universal bound.

## Measurement boundary

For each call the benchmark records four high-resolution timestamps:

1. Immediately before invoking `authorize()`.
2. At entry to the injected verifier opener.
3. At the end of the response context manager's `__exit__`, after body retrieval.
4. Immediately after `authorize()` returns.

`total_ns = t4 - t1`, `verifier_ns = t3 - t2`, and
`guard_ns = total_ns - verifier_ns`. The subtraction includes the full transport
boundary, not just opener construction. There is no actual network or verifier
execution: a deterministic context-manager stub returns pre-serialized JSON.

Included: input validation, envelope construction, JSON encoding, URL/request
construction, response JSON decoding, decision interpretation, and result creation.
Timer calls and stub dispatch/return overhead outside the excluded interval remain
included conservatively. Sample bookkeeping, result assertions, fixture generation,
imports, warm-up, statistics, environment capture, and file output are outside timing.
Garbage collection is left at Python's default; no samples or outliers are discarded.

Existing profile/signing helpers generate a fresh ES256-signed root and delegated
chain in memory before timing. Single requests present the root as coordinator;
chain requests present all four credentials as payments agent. Both use
`vendor_payment:register`, amount 7000 USD, approved vendor `V-VENDOR`, 4.9 percent
price increase, journal `BNK1`, and the signed PO/line/original-price/currency context.
Private keys and JWTs are never saved. These are locally generated valid-profile
credentials, not credentials registered with a live issuer. The stub does not verify
signatures, delegation, permissions, revocation, or constraints.

The same 559-byte representative allow response is used for both paths so response
parsing work is comparable. Repeated idempotency keys have no semantics in this stub;
this benchmark measures neither replay handling nor cache performance.

Statistics use integer nanoseconds before conversion to milliseconds. p95 uses
nearest rank: sorted sample at `ceil(0.95 * count) - 1`. Each path passes only when
its **maximum** is <= 50 ms; the process exits 1 if either path exceeds the threshold.

## Reproduce

From the repository root, install the existing `requirements.txt` into your Python
virtual environment if necessary. No Docker services, network, or persistent keys
are required. On Windows:

```powershell
.venv/Scripts/python.exe -B -m scripts.benchmark_authorization --calls 100 --warmup 20
.venv/Scripts/python.exe -B -m unittest tests.test_authorization_benchmark tests.test_authorization tests.test_procurement_demo tests.test_issue_root
```

On Linux/macOS, use `.venv/bin/python` in the same commands. Add
`--output docs/authorization-overhead-results.json` to replace the recorded JSON
with a new run; update this results table when publishing new numbers. The CLI
rejects fewer than 100 measured calls and negative warm-up counts.

Automated tests use a fake monotonic clock to verify transport subtraction and
warm-up exclusion, known samples to verify every statistic and inclusive threshold,
and invalid sample rejection. Performance is assessed by the standalone script,
not a hardware-dependent unit-test threshold.

Verification on this run: 23 focused benchmark/authorization/demo/root tests passed.
The full repository suite ran 104 tests: 103 passed, one existing
`test_codec_copy_is_identical` failed because the untouched codec copies use LF
and CRLF in this checkout. W5.1 behavior and those files were not changed.
