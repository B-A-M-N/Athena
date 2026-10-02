"""Keep embedded repository fixtures out of Athena's test discovery."""

from __future__ import annotations

collect_ignore_glob = ["fixtures/*/tests/test_*_visible.py"]
