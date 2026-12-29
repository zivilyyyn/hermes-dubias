"""Single round, credential-free SDK interpreter. JSON lines over private pipes."""
import json
import sys
import threading
import time
from importlib.metadata import version


def detect(cache, exchange):
    import lmfpd

    detector = lmfpd.load(cache=cache, ttl=86400)
    challenges = lmfpd.generate_challenges(3)
    if len(challenges) != 3 or any(type(c["expected_count"]) is not int or
                                   c["expected_count"] <= 0 for c in challenges):
        raise ValueError
    replies = exchange([c["prompt"] for c in challenges])
    if not isinstance(replies, list) or len(replies) != 3:
        raise ValueError
    analysis = detector.analyze([
        {"text": reply, "expected_count": challenge["expected_count"]}
        for challenge, reply in zip(challenges, replies)
    ])
    rows = analysis["results"]
    return {
        "built_at": detector.built_at,
        "status": "ranked" if rows else "unranked",
        "candidates": [r["model"] for r in rows],
        "probabilities": [r["probability"] for r in rows],
        "reason": analysis["evidence"]["reason"],
        **{k: analysis[k] for k in ("decision", "used_outputs", "probability", "probability_status")},
    }


def send(value):
    print(json.dumps(value, allow_nan=False), flush=True)


def exchange(prompts):
    send(prompts)
    return json.loads(sys.stdin.buffer.readline(1300000))


def main():
    if version("lmfpd") != "0.4.0":
        raise RuntimeError
    before = set(threading.enumerate())
    try:
        send(detect(sys.argv[1], exchange))
    finally:
        # lmfpd 0.4 refreshes stale data on a daemon. Flush the result first.
        deadline = time.monotonic() + 180
        for thread in set(threading.enumerate()) - before:
            if thread.daemon:
                thread.join(max(0, deadline - time.monotonic()))


if __name__ == "__main__":
    main()
