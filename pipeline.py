"""Collect and publish monthly benchmark data; no credentials are stored in the image."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from huggingface_hub import HfApi

SOURCE = Path(__file__).resolve().parent
TARGETS = {
    "congressional_data": "hazylavender/CongressionalDataset",
    "biorxiv_result": "hazylavender/biorxiv-abstract",
}


def collection_month(env, today=None):
    year, month = env.get("YEAR"), env.get("MONTH")
    if not year and not month:
        today = today or datetime.now(timezone.utc).date()
        previous = today.replace(day=1) - timedelta(days=1)
        return previous.year, previous.month
    if not year or not month:
        raise ValueError("Set both YEAR and MONTH, or neither")
    year, month = int(year), int(month)
    datetime(year, month, 1)
    return year, month


def monthly_files(work, stamp):
    return [
        (work / "result" / f"congressional_data_{stamp}.json", TARGETS["congressional_data"]),
        (work / "result" / "bio" / f"biorxiv_result_{stamp}.json", TARGETS["biorxiv_result"]),
    ]


COLLECTORS = {
    "ca": ("ca_parliament_v2.py", "CA"),
    "gbr": ("gbr_parliament.py", "GBR"),
    "us": ("us_congress.py", "USA"),
    "bio": ("biorxiv.py", None),
}
COUNTRY_ORDER = ("ca", "us", "gbr")
MAX_COLLECTION_ATTEMPTS = 3


class UnexpectedEmpty(ValueError):
    pass


def expected_empty_rules(values, stamp):
    """Explicit, month-specific evidence; no recurring month-of-year exceptions."""
    rules = {}
    for value in values:
        scope, sep, reason = value.partition("=")
        month, colon, key = scope.partition(":")
        if not sep or not colon or month != stamp or key not in COLLECTORS or not reason.strip():
            raise ValueError(f"Expected --allow-empty {stamp}:COLLECTOR=REASON "
                             "(collector: ca, gbr, us, bio)")
        if key in rules:
            raise ValueError(f"Duplicate expected-empty rule for {key}")
        rules[key] = reason.strip()
    return rules


def collector_path(work, stamp, key):
    filename = f"biorxiv_result_{stamp}.json" if key == "bio" else f"{stamp}.json"
    return work / "result" / key / filename


def read_records(path):
    with path.open(encoding="utf-8") as stream:
        rows = json.load(stream)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Expected JSON array of objects: {path}")
    return rows


def validate(path, allow_empty=False):
    rows = read_records(path)
    if not rows and not allow_empty:
        raise UnexpectedEmpty(f"Unexpected empty dataset: {path}")
    return len(rows)


def collector_records(work, stamp, key, rules):
    rows = read_records(collector_path(work, stamp, key))
    code = COLLECTORS[key][1]
    if code and any(row.get("country") != code or
                    not isinstance(row.get("date_str"), str) or
                    not row["date_str"].startswith(stamp + "-") for row in rows):
        raise ValueError(f"Wrong country or month in {key} records for {stamp}")
    if not rows:
        if key not in rules:
            raise UnexpectedEmpty(f"{key} {stamp}: zero records without verified empty exception")
        print(f"EXPECTED_EMPTY {key} {stamp}: {rules[key]}", flush=True)
    else:
        print(f"SUCCESS {key} {stamp}: {len(rows)} records", flush=True)
    return rows


def collect_one(work, stamp, key, rules, env):
    script = COLLECTORS[key][0]
    path = collector_path(work, stamp, key)
    for attempt in range(1, MAX_COLLECTION_ATTEMPTS + 1):
        # Never accidentally validate a stale result left by a prior attempt.
        path.unlink(missing_ok=True)
        print(f"Collecting {key} {stamp}: attempt {attempt}/{MAX_COLLECTION_ATTEMPTS}", flush=True)
        try:
            subprocess.run([sys.executable, str(SOURCE / script)], cwd=work, env=env, check=True)
        except subprocess.CalledProcessError:
            # Request-level retries are handled by each collector. A failed
            # process must not be treated as an approved empty collection.
            path.unlink(missing_ok=True)
            raise
        try:
            collector_records(work, stamp, key, rules)
            return
        except (UnexpectedEmpty, FileNotFoundError) as exc:
            if attempt == MAX_COLLECTION_ATTEMPTS:
                raise
            delay = 60 * 2 ** (attempt - 1)
            print(f"RETRY {key} {stamp}: {exc}; sleeping {delay}s", flush=True)
            time.sleep(delay)


def validate_run(work, stamp, rules):
    """Recheck all component files and the exact combined output before upload."""
    expected = []
    for key in COUNTRY_ORDER:
        expected.extend(collector_records(work, stamp, key, rules))
    bio = collector_records(work, stamp, "bio", rules)
    files = monthly_files(work, stamp)
    combined = read_records(files[0][0])
    if combined != expected:
        raise ValueError(f"Combined congressional data does not match country files: {stamp}")
    # Empty aggregate is only permitted when all its component files were
    # independently accepted as expected empty.
    empty_paths = set()
    if not combined:
        empty_paths.add(files[0][0])
    if not bio:
        empty_paths.add(files[1][0])
    return empty_paths


def run_fingerprints(work, stamp):
    paths = {key: collector_path(work, stamp, key) for key in COLLECTORS}
    paths["combined"] = monthly_files(work, stamp)[0][0]
    result = {}
    for key, path in paths.items():
        with path.open("rb") as stream:
            result[key] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def mark_complete(work, stamp, rules):
    marker = work / "collection-complete.json"
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(json.dumps({"month": stamp, "expected_empty": rules,
                                     "sha256": run_fingerprints(work, stamp)}, indent=2),
                         encoding="utf-8")
    temporary.replace(marker)


def verify_completed_run(work, stamp, rules):
    # A failed run can leave partial files; upload-only may not bypass collection.
    marker = work / "collection-complete.json"
    if not marker.is_file():
        raise ValueError("No completed collection marker; collect again with this version")
    metadata = json.loads(marker.read_text(encoding="utf-8"))
    if (metadata.get("month") != stamp or metadata.get("expected_empty") != rules or
            metadata.get("sha256") != run_fingerprints(work, stamp)):
        raise ValueError("Collection files, month or expected-empty rules changed; recollect")


def publish(api, files, empty_paths=()):
    # Validate both files before publishing either.
    planned = [(path, repo, validate(path, allow_empty=path in empty_paths)) for path, repo in files]
    for path, repo, count in planned:
        info = api.repo_info(repo_id=repo, repo_type="dataset", revision="main")
        if api.file_exists(repo_id=repo, filename=path.name, repo_type="dataset", revision=info.sha):
            print(f"Already uploaded: {repo}/{path.name}", flush=True)
            continue
        api.upload_file(path_or_fileobj=str(path), path_in_repo=path.name,
                        repo_id=repo, repo_type="dataset", revision="main",
                        parent_commit=info.sha, commit_message=f"Upload {path.name}")
        print(f"Uploaded {count} records: {repo}/{path.name}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--collect-only", action="store_true", help="Collect and validate without publishing")
    mode.add_argument("--upload-only", type=Path, metavar="RUN_DIR", help="Upload files from a completed run")
    parser.add_argument("--allow-empty", action="append", default=[], metavar="YYYY-MM:COLLECTOR=REASON",
                        help="Accept a successful empty collection only after verifying the source")
    args = parser.parse_args()
    year, month = collection_month(os.environ)
    stamp = f"{year:04d}-{month:02d}"
    try:
        rules = expected_empty_rules(args.allow_empty, stamp)
    except ValueError as exc:
        parser.error(str(exc))
    api = None
    if not args.collect_only:
        token = os.environ.get("HF_TOKEN")
        if not token:
            parser.error("Set HF_TOKEN at runtime")
        api = HfApi(token=token)
        api.whoami()
    if args.upload_only:
        work = args.upload_only.resolve()
        verify_completed_run(work, stamp, rules)
    else:
        if not os.environ.get("GOVINFO_API_KEY"):
            parser.error("Set GOVINFO_API_KEY at runtime")
        work = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=Path.cwd()))
        print(f"Collecting {stamp}; output directory: {work}", flush=True)
        env = dict(os.environ, YEAR=str(year), MONTH=str(month))
        # Do not expose the Hub token to collector subprocesses.
        env.pop("HF_TOKEN", None)
        for key in COLLECTORS:
            collect_one(work, stamp, key, rules, env)
        subprocess.run([sys.executable, str(SOURCE / "postprocess.py")], cwd=work, env=env, check=True)
    files = monthly_files(work, stamp)
    empty_paths = validate_run(work, stamp, rules)
    if not args.upload_only:
        mark_complete(work, stamp, rules)
    if args.collect_only:
        for path, _ in files:
            print(f"Validated {validate(path, allow_empty=path in empty_paths)} records: {path}")
    else:
        publish(api, files, empty_paths)


if __name__ == "__main__":
    main()
