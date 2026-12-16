"""Run one read-only Claude Code scenario. An answer still needs grading."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


COMMAND = ["claude", "-p", "--restricted", "--strict-mcp-config", "--disable-slash-commands",
           "--effort", "low", "--no-session-persistence", "--tools", "Read",
           "--allowedTools", "Read", "--output-format", "json"]


def fingerprints(files):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def has_answer(record):
    return (isinstance(record, dict) and isinstance(record.get("result"), str)
            and record["result"].strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    prompt = sys.stdin.read()
    if not prompt.strip():
        sys.exit("empty prompt")
    inputs = dict(command=COMMAND, prompt=prompt, root=str(Path.cwd()),
                  sources=fingerprints(args.sources))
    # Reserve before invoking Claude. A concurrent or interrupted run cannot be replayed.
    try:
        out = args.output.open("x", encoding="utf-8")
    except FileExistsError:
        saved = json.loads(args.output.read_text(encoding="utf-8"))
        if not has_answer(saved) or saved.get("inputs") != inputs:
            sys.exit("inputs changed or incomplete evidence")
        print("reused", args.output)
        return
    with out:
        result = subprocess.run(COMMAND, input=prompt, text=True, capture_output=True, check=True)
        response = json.loads(result.stdout)
        if (not has_answer(response) or response.get("is_error") is not False
                or response.get("subtype") != "success"):
            sys.exit("Claude did not return a successful answer")
        if inputs["sources"] != fingerprints(args.sources):
            sys.exit("sources changed during the run")
        counts = ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                  "cache_read_input_tokens")
        usage = {k: v for k, v in (response.get("usage") or {}).items() if k in counts}
        json.dump(dict(inputs=inputs, result=response["result"], usage=usage),
                  out, ensure_ascii=False)
    print("recorded", args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"check case before retrying ({type(error).__name__})")
