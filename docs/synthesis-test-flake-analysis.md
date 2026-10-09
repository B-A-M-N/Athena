# Synthesis Test Suite: Order-Dependent Failure Characterization

## Summary

The synthesis test suite (`tests/unit/synthesis/test_synthesis.py`) exhibits
consistent order-dependent failures when run as a full file (19 failures /
38 passes). Every failing test passes when run in isolation or in small
groups. This is **not** a bwrap or resource-exhaustion issue.

## Evidence

### Not resource exhaustion

| Resource | Observed limit | Status |
|---|---|---|
| `kernel.pid_max` | 4,194,304 | Not constrained |
| `ulimit -u` (max user processes) | 54,879 | Not constrained |
| cgroup PID limit | none at root cgroup v2 | Not constrained |
| `bwrap --ro-bind / / --dev-bind /dev /dev echo` | exits 0 | Sandbox functional |

No `Resource temporarily unavailable` (EAGAIN) appears in any failure.
All failures are semantic assertion mismatches (e.g. `'execution_only' !=
'verified'`, `CapabilityResultStatus.FAILED is not CapabilityResultStatus.OK`).

### Not bwrap failure

A direct `bwrap` invocation succeeds. Each synthesized-child invocation
wraps a fresh `sys.executable -c` in `sandbox_argv()` with its own
`tempfile.mkdtemp()` root. There is no shared namespace across tests.

### Order-dependent trigger

Bisection of the 57-test file in `-p no:randomly` order narrowed the
minimum reproducible poison pair to:

1. `test_generated_host_calls_reenter_dispatcher_from_child`
2. `test_generated_validation_rejects_undeclared_native_write`

Running (1) followed by (2) under pytest consistently produces the failure
in (2): the assertion

```python
assert any(
    "outside its parent authority ceiling" in str(detail.get("stderr"))
    for detail in validated.validation["details"]
)
```

fails because the child's `stderr` no longer contains the
`generated call attempts effects outside its parent authority ceiling`
message. The child still fails (the test's first assertion
`all_passed is False` holds), but for a different, unstated reason.

### Not reproducible outside pytest

An equivalent standalone `asyncio.run()` script that executes the same two
`engine.validate()` calls in the same order **passes** and produces the
expected `authority ceiling` stderr. This means the poisoning is specific
to the pytest execution environment (fixtures, event-loop management,
`tmp_path` cleanup, or process-group teardown), not to Athena's synthesis
engine, sandbox runner, or child runtime.

## Root-cause hypothesis

The reenter test spawns a real bwrap-wrapped child process that writes to
the parent's stdin/stdout pipes through `GeneratedToolHost.call()`. Under
pytest, some residual state from that child (file descriptor, event-loop
reader task, process-group membership, or `asyncio` stream-reader mark)
survives the test and changes how the next test's child reports its failure
through stderr. The engine instance is fresh in each test, so the state
resides at the process or event-loop level, not in `SynthesisEngine`.

## Recommended next actions (separate from remediation)

1. Add a `pytest` autouse fixture in the synthesis suite that drains or
   closes any inherited child-process file descriptors between tests.
2. Run the synthesis suite in a dedicated low-concurrency lane as the
   report suggested, rather than converting to unconditional skips.
3. If the drain fixture does not resolve it, instrument
   `ValidationSandboxRunner._run_case_sandbox()` to dump the full child
   `stderr` (not the last 300 bytes) on expected failure to expose the
   alternate failure cause.
