"""Starting the generated-runtime child process.

Split out of :mod:`athena.synthesis.runtime` alongside the termination
mechanics, because start and stop are one concern: the lifetime of a single
sandboxed child.

`start_new_session=True` is the load-bearing detail. It puts the child in its
own process group so the tree-kill on shutdown can reap every descendant it
spawned. Without it, a generated tool that forked a grandchild would leave
that grandchild alive after the parent-side host closed.

The stderr drain starts with the process rather than lazily, so a chatty child
cannot fill its pipe buffer and deadlock against a parent that is not reading.
"""

from __future__ import annotations

import asyncio
from typing import Any

from athena.execution.process_tree import spawn_owned_async

__all__ = ["start_generated_process"]


async def start_generated_process(
    *,
    argv: tuple[str, ...],
    env: dict[str, str],
    on_stderr: Any,
    limits=None,
) -> tuple[Any, asyncio.Task]:
    """Spawn the sandboxed generated runtime; return ``(process, stderr_task)``.

    The spawn goes through the execution-owned primitive so the persistent
    session enforces the same process-group, cgroup, and RLIMIT containment
    as an ephemeral generated child. The supplied ``limits`` object is passed
    directly to the spawn authority rather than attached as metadata after
    the process already exists.
    """
    process = await spawn_owned_async(
        list(argv),
        env=env,
        resource_limits=limits,
    )
    assert process.stderr is not None
    return process, asyncio.create_task(on_stderr(process.stderr))
