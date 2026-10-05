"""Generated-runtime adversarial containment (audit item 7 residual).

Static security_checks must reject process spawning through aliases,
imported symbols, multiprocessing, os.fork/posix_spawn, and asyncio
subprocess APIs. The bounded process-bomb test verifies the execution-
owned sandbox enforces its resource limit rather than exhausting the host.
"""

from __future__ import annotations

import ast

import pytest

from athena.affordances.validation_checks import security_checks


def _checks(source: str, *, aliases: dict | None = None):
    tree = ast.parse(source)
    return security_checks(tree, aliases=aliases)


def _assert_rejected(source: str, *, aliases: dict | None = None) -> None:
    checks = _checks(source, aliases=aliases)
    security = [c for c in checks if c.name == "security"]
    assert security and security[0].status == "failed", (
        f"expected rejection for:\n{source}\ngot: {[(c.name, c.status) for c in checks]}"
    )


# --- Static rejection matrix ---


def test_direct_subprocess_import_rejected():
    _assert_rejected(
        "import subprocess\n"
        "def run(args):\n"
        "    subprocess.run(['ls'])\n"
    )


def test_aliased_subprocess_rejected():
    _assert_rejected(
        "import subprocess as sp\n"
        "def run(args):\n"
        "    sp.Popen(['ls'])\n"
    )


def test_from_import_subprocess_rejected():
    _assert_rejected(
        "from subprocess import Popen\n"
        "def run(args):\n"
        "    Popen(['ls'])\n"
    )


def test_multiprocessing_import_rejected():
    _assert_rejected(
        "import multiprocessing\n"
        "def run(args):\n"
        "    multiprocessing.Process(target=print).start()\n"
    )


def test_multiprocessing_aliased_rejected():
    _assert_rejected(
        "import multiprocessing as mp\n"
        "def run(args):\n"
        "    mp.Process(target=print).start()\n"
    )


def test_os_fork_rejected():
    _assert_rejected(
        "import os\n"
        "def run(args):\n"
        "    os.fork()\n"
    )


def test_os_posix_spawn_rejected():
    _assert_rejected(
        "import os\n"
        "def run(args):\n"
        "    os.posix_spawn('ls', ['ls'], {})\n"
    )


def test_asyncio_subprocess_exec_rejected():
    _assert_rejected(
        "import asyncio\n"
        "def run(args):\n"
        "    asyncio.get_event_loop().run_until_complete(\n"
        "        asyncio.create_subprocess_exec('ls')\n"
        "    )\n"
    )


def test_asyncio_subprocess_shell_rejected():
    _assert_rejected(
        "import asyncio\n"
        "def run(args):\n"
        "    asyncio.get_event_loop().run_until_complete(\n"
        "        asyncio.create_subprocess_shell('ls')\n"
        "    )\n"
    )


def test_ctypes_cdll_rejected():
    _assert_rejected(
        "import ctypes\n"
        "def run(args):\n"
        "    ctypes.CDLL('libc.so.6')\n"
    )


def test_ctypes_aliased_rejected():
    _assert_rejected(
        "import ctypes as c\n"
        "def run(args):\n"
        "    c.CDLL('libc.so.6')\n"
    )


def test_imported_alias_os_fork_rejected():
    _assert_rejected(
        "import os\n"
        "fork = os.fork\n"
        "def run(args):\n"
        "    fork()\n"
    )


def test_imported_alias_subprocess_call_rejected():
    _assert_rejected(
        "from subprocess import call\n"
        "def run(args):\n"
        "    call(['ls'])\n"
    )


def test_indirect_import_alias_rejected():
    _assert_rejected(
        "import subprocess\n"
        "sub = subprocess\n"
        "def run(args):\n"
        "    sub.Popen(['ls'])\n"
    )


def test_imported_os_alias_fork_rejected():
    _assert_rejected(
        "import os\n"
        "my_os = os\n"
        "def run(args):\n"
        "    my_os.fork()\n"
    )


# --- Safe code must still pass ---


def test_normal_generated_code_passes():
    checks = _checks(
        "def run(args):\n"
        "    return {'value': args['value']}\n"
    )
    security = [c for c in checks if c.name == "security"]
    assert security and security[0].status == "passed"


def test_safe_import_not_rejected():
    checks = _checks(
        "import json\n"
        "def run(args):\n"
        "    return json.loads(args['text'])\n"
    )
    security = [c for c in checks if c.name == "security"]
    assert security and security[0].status == "passed"


# --- Bounded process-bomb test (execution-owned sandbox) ---


@pytest.mark.asyncio
async def test_process_bomb_hits_resource_limit_not_host_exhaustion():
    """A generated capability that spawns unbounded children must hit the
    sandbox's resource limit rather than exhausting the host.

    This test uses the execution-owned spawn primitive with a hard NPROC
    rlimit. The child's forking loop fails when it exceeds the limit; the
    host never exhausts. This is the slow/adversarial lane -- it may be
    skipped on constrained hosts with ATHENA_SKIP_BWRAP_HEAVY=1.
    """
    import os
    from athena.execution.process_tree import spawn_owned_async
    from athena.protocol.execution import ExecutionLimits

    if os.environ.get("ATHENA_SKIP_BWRAP_HEAVY") == "1":
        pytest.skip("bwrap-heavy adversarial test skipped for constrained host")

    # The child tries to fork 50 processes; the rlimit caps it far below.
    bomb_source = (
        "import os, sys\n"
        "children = []\n"
        "try:\n"
        "    for i in range(50):\n"
        "        pid = os.fork()\n"
        "        if pid == 0:\n"
        "            os._exit(0)\n"
        "        children.append(pid)\n"
        "except OSError:\n"
        "    print(f'fork blocked at {len(children)}')\n"
        "    sys.exit(0)\n"
        "# Do not wait: reaping 50 zombie children would exceed the test "
        "timeout even when the limit fires early. The parent exits; the "
        "sandbox owns the process group and reaps on teardown.\n"
        "print(f'forked {len(children)}')\n"
    )
    bomb_path = os.path.join(
        os.environ.get("ATHENA_TEST_TMPDIR", "/tmp"), "athena_bomb_test.py"
    )
    with open(bomb_path, "w") as f:
        f.write(bomb_source)

    limits = ExecutionLimits(max_processes=4, max_memory_mb=64, max_cpu_seconds=5)
    try:
        process = await spawn_owned_async(
            ["python3", bomb_path],
            resource_limits=limits,
        )
        stdout, stderr = await process.communicate()
        output = stdout.decode()
        assert process.returncode == 0, f"unexpected exit: {process.returncode} {stderr.decode()}"
        assert "fork blocked" in output or "forked" in output, output
        # If it forked, it must have forked far fewer than 50.
        if "forked" in output:
            count = int(output.strip().split("forked ")[1])
            assert count <= 4, f"forked {count} > rlimit 4"
    finally:
        try:
            os.unlink(bomb_path)
        except OSError:
            pass
