"""F5: execution preflight must ask the backend that will execute, not the host."""

from __future__ import annotations


from athena.capabilities.execution_preconditions import check_execution_preconditions


class _BackendReadiness:
    def __init__(self, backend_runtimes, local_runtimes):
        self.backend_runtimes = backend_runtimes
        self.local_runtimes = local_runtimes

    def __call__(self, backend, runtime):
        supported = {r.casefold() for r in self.backend_runtimes}
        local = {r.casefold() for r in self.local_runtimes}
        if backend == "local":
            return {"available": runtime in local, "reason": None if runtime in local else f"runtime unavailable: {runtime}"}
        return {"available": runtime in supported, "reason": None if runtime in supported else f"backend {backend!r} does not support runtime {runtime!r}"}


def _args(language="python"):
    return {"language": language, "code": "pass"}


def _workspace(backend=None):
    from athena.protocol.tasks import WorkspaceSpec
    return WorkspaceSpec(id="ws", root="/tmp", execution_backend=backend)


def test_host_lacks_runtime_but_backend_has_it():
    """A container/remote backend that supports Python must admit the request
    even when the local host runtime registry does not (overcorrection quadrant)."""
    readiness = _BackendReadiness(backend_runtimes=["python", "shell"], local_runtimes=[])
    pre, refusal = check_execution_preconditions(
        args=_args(), runtime_readiness=readiness, workspace=_workspace("container"),
        resolve_cwd=lambda ws, cwd: "/tmp", map_runtime=lambda lang: lang, languages=frozenset({"python", "shell"}),
    )
    assert pre is not None
    assert refusal is None


def test_host_has_runtime_but_backend_lacks_it():
    """A backend that does not support the runtime must reject before execution,
    even when the host runtime registry has it (undercorrection quadrant)."""
    readiness = _BackendReadiness(backend_runtimes=["shell"], local_runtimes=["powershell"])
    pre, refusal = check_execution_preconditions(
        args=_args("powershell"), runtime_readiness=readiness, workspace=_workspace("container"),
        resolve_cwd=lambda ws, cwd: "/tmp", map_runtime=lambda lang: lang, languages=frozenset({"python", "shell", "powershell"}),
    )
    assert pre is None
    assert "does not support runtime" in refusal


def test_local_backend_uses_local_runtime_registry():
    """For local backends, the local runtime registry remains the authority."""
    readiness = _BackendReadiness(backend_runtimes=[], local_runtimes=["python"])
    pre, refusal = check_execution_preconditions(
        args=_args(), runtime_readiness=readiness, workspace=_workspace(),
        resolve_cwd=lambda ws, cwd: "/tmp", map_runtime=lambda lang: lang, languages=frozenset({"python", "shell"}),
    )
    assert pre is not None

def test_both_lack_runtime():
    readiness = _BackendReadiness(backend_runtimes=["shell"], local_runtimes=[])
    pre, refusal = check_execution_preconditions(
        args=_args("python"), runtime_readiness=readiness, workspace=_workspace("container"),
        resolve_cwd=lambda ws, cwd: "/tmp", map_runtime=lambda lang: lang, languages=frozenset({"python", "shell"}),
    )
    assert pre is None
    assert "does not support runtime" in refusal
