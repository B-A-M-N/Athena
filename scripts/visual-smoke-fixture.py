"""Shape the projection a visual-smoke capture runs against.

This was a Python one-liner inside a shell `$( ... )` inside double quotes.
Adding a multi-line dict to it made the shell try to execute the Python as
shell, and even before that it was unreadable. A file has no quoting hazards
and can be read, which is why the fixture shaping lives here rather than inline.
"""

import json
import os
import sys

fixture = json.loads(os.environ["FIXTURE_PROJECTION"])
mode = os.environ["SCENE_MODE"]

if mode == "approval":
    fixture["attention_items"] = [
        {
            "id": "approval:visual-smoke",
            "approval_id": "apr-visual-smoke",
            "kind": "approval",
            "severity": "warning",
            "title": "APPROVAL REQUIRED",
            "summary": "write workspace",
            "requires_action": True,
            "scopes": ["call", "task"],
            "related_object_id": "op-01",
        }
    ]
elif mode == "failure":
    fixture["attention_items"] = [
        {
            "id": "event:visual-smoke",
            "kind": "notification",
            "severity": "failure",
            "title": "EVENT",
            "summary": "visual verification failed",
            "requires_action": False,
            "related_object_id": "op-01",
        }
    ]

# The reading scene draws the file it is given and a placeholder when it is
# given none. Without a code_view every read golden showed only the placeholder,
# so the branch that draws real text - the part that makes the scene worth
# looking at - was never exercised by a reviewed image. The fragment is a small
# realistic Rust sample with real indentation, so the golden shows the layout
# preserving structure rather than a flat list of marks.
if mode == "read":
    fixture["code_view"] = {
        "path": "native.rs",
        "language": "rust",
        "text": "",
        "lines": [
            "    fn draw(x: f32) {",
            "        if x > 0.0 {",
            "            plot(x);",
            "        }",
            "    }",
        ],
        "diff": [],
        "mutation_state": "none",
        "preview_truncated": False,
    }

sys.stdout.write(json.dumps(fixture))
