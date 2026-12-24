"""What GitHub answers, shared by the tests."""

import base64

files = [{"filename": "a.py", "changes": 2, "patch": "@@ -4,2 +4,2 @@\n x\n-y\n+z"}]
finding = {"path": "a.py", "line": 5, "body": "Invalid return", "severity": "high"}
pr = {
    "base": {"sha": "base"},
    "title": "test",
    "draft": False,
    "author_association": "OWNER",
    "state": "open",
    "head": {"sha": "abc"},
}


def encode(content):
    return {
        "content": base64.b64encode(content).decode(),
        "size": len(content),
        "type": "file",
        "encoding": "base64",
    }
