"""Offline TLC checks and counterexamples. No Relay installation or network needed."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from formal import replay

# Official v1.8.0 release asset. No discovery on the classpath or downloads.
SHA256 = "31fe0a81bb10c68f42b1a3fbfb9b3134122e866bfe6191869291b4d41a55191c"
CONTROLS = {
    "Dispatch": {
        "resend": "AtMostOneSend",
        "replace": "FirstAnswerKept",
        "stale": "CurrentReceiptOnly",
    },
    "Sync": {"overwrite": "NoLostUpdate", "staleReview": "NoLostUpdate"},
    "Council": {
        "auto": "HumanApproved",
        "stalePin": "HumanApproved",
        "partial": "BothDelivered",
        "publishOld": "FreshReport",
    },
}


def model_digest(name):
    spec = ROOT / "formal" / name
    parts = [spec.with_suffix(ext).read_bytes() for ext in (".tla", ".cfg")]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def states(dump, count):
    # TLC may emit the same state again during temporal checking.
    unique = {}
    for block in dump.strip().split("\n\n") if dump.strip() else []:
        lines = block.splitlines()
        if not re.fullmatch(r"State \d+:", lines[0]):
            raise ValueError("Bad TLC state header")
        data = dict(re.findall(r"^/\\ (\w+) = (.+)$", block, re.MULTILINE))
        if not data or len(data) != len(lines) - 1:
            raise ValueError("Unsupported TLC state format")
        unique[tuple(sorted(data.items()))] = data
    if len(unique) != count or not count:
        raise ValueError("Incomplete TLC state dump")
    return list(unique.values())


def counterexample(code, log, invariant):
    trace = re.findall(r"^State \d+: <([^>]+?) line \d+,", log, re.MULTILINE)
    if code != 12 or f"Invariant {invariant} is violated." not in log or not trace:
        raise ValueError(f"Expected a counterexample to {invariant}\n{log}")
    return {"invariant": invariant, "steps": trace}


def invoke(jar, work, name, *, dump=False):
    cmd = [
        "java",
        "-Xmx256m",
        "-XX:+UseParallelGC",
        "-cp",
        str(jar),
        "tlc2.TLC",
        "-workers",
        "1",
        "-seed",
        "42",
        "-fp",
        "0",
        "-noGenerateSpecTE",
    ]
    if dump:
        cmd.extend(["-dump", "reachable"])
    return subprocess.run(
        [*cmd, f"{name}.tla"],
        cwd=work,
        timeout=60,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={
            k: v
            for k, v in os.environ.items()
            if k not in {"CLASSPATH", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"}
        },
    )


def check(jar, name, fault=None):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        spec = ROOT / "formal" / name
        shutil.copyfile(spec.with_suffix(".tla"), work / f"{name}.tla")
        cfg = spec.with_suffix(".cfg").read_text()
        if cfg.count('Fault = "none"') != 1:
            raise ValueError(f"Expected a single unmodified Fault in {name}.cfg")
        cfg = cfg.replace('"none"', json.dumps(fault or "none"))
        (work / f"{name}.cfg").write_text(cfg)
        result = invoke(jar, work, name, dump=not fault)
        log = result.stdout
        if fault:
            return counterexample(result.returncode, log, CONTROLS[name][fault])
        counts = re.search(r"(\d+) states generated, (\d+) distinct states found", log)
        if result.returncode or "No error has been found" not in log or not counts:
            raise ValueError(log)
        generated, distinct = map(int, counts.groups())
        rows = states((work / "reachable.dump").read_text(), distinct)
        observed = replay.CHECKS[name](rows)
        return {"generated": generated, "distinct": distinct, "replay": observed}


@contextmanager
def verified_jar(source):
    # Execute only the bytes we actually hashed, even if source is later replaced.
    with tempfile.TemporaryDirectory() as tmp:
        jar = Path(tmp) / "tla2tools.jar"
        shutil.copyfile(source, jar)
        if hashlib.sha256(jar.read_bytes()).hexdigest() != SHA256:
            raise ValueError("Expected the official v1.8.0 tla2tools.jar (see formal/README.md)")
        yield jar


def run(source):
    report = {}
    with verified_jar(source) as jar:
        for name, faults in CONTROLS.items():
            report[name] = {"model_sha256": model_digest(name), **check(jar, name)}
            report[name]["controls"] = {f: check(jar, name, f) for f in faults}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", required=True, type=Path, help="Local v1.8.0 tla2tools.jar")
    try:
        print(json.dumps(run(parser.parse_args().jar), indent=2))
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"TLA+ check failed: {error}")
