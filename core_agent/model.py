"""Let an optional local language model prioritize one reviewed Open5GS check."""

import json
from http.client import HTTPConnection, HTTPException

from .runbooks import Guide


def prioritize(guide: Guide, evidence: dict[str, float], port: int) -> int:
    """Return an allowlisted check index. No generated prose or commands are used."""
    prompt = {
        "observation": guide.title,
        "scope": guide.meaning,
        "metrics": evidence,
        "checks": dict(enumerate(guide.checks)),
    }
    choices = list(range(len(guide.checks)))
    body = {
        "model": "local",
        "temperature": 0,
        "max_tokens": 24,
        "messages": [
            {"role": "system", "content": (
                "You triage a standalone Open5GS lab. Choose the best first diagnostic "
                "check from the supplied Open5GS guidance based on the observed metrics. "
                "Missing metrics are unknown. Return only the JSON object with the check index."
            )},
            {"role": "user", "content": json.dumps(prompt)},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "triage",
                "schema": {
                    "type": "object",
                    "properties": {"check": {"type": "integer", "enum": choices}},
                    "required": ["check"],
                    "additionalProperties": False,
                },
            },
        },
    }
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST", "/v1/chat/completions", json.dumps(body),
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status == 200:
            result = json.loads(response.read(16384))
            answer = json.loads(result["choices"][0]["message"]["content"])
            index = answer["check"]
            if type(index) is int and index in choices:
                return index
    except (OSError, HTTPException, IndexError, KeyError, TypeError, ValueError):
        pass
    finally:
        connection.close()
    raise ValueError("Local model unavailable or invalid check")
