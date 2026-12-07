"""Collect and publish monthly benchmark data; no credentials are stored in the image."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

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


def validate(path):
    with path.open(encoding="utf-8") as stream:
        rows = json.load(stream)
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Expected a nonempty JSON array of objects: {path}")
    return len(rows)


def publish(api, files):
    # Validate both files before publishing either.
    planned = [(path, repo, validate(path)) for path, repo in files]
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
    args = parser.parse_args()
    year, month = collection_month(os.environ)
    stamp = f"{year:04d}-{month:02d}"
    api = None
    if not args.collect_only:
        token = os.environ.get("HF_TOKEN")
        if not token:
            parser.error("Set HF_TOKEN at runtime")
        api = HfApi(token=token)
        api.whoami()
    if args.upload_only:
        work = args.upload_only.resolve()
    else:
        if not os.environ.get("GOVINFO_API_KEY"):
            parser.error("Set GOVINFO_API_KEY at runtime")
        work = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=Path.cwd()))
        print(f"Collecting {stamp}; output directory: {work}", flush=True)
        env = dict(os.environ, YEAR=str(year), MONTH=str(month))
        # Do not expose the Hub token to collector subprocesses.
        env.pop("HF_TOKEN", None)
        for script in ("ca_parliament_v2.py", "gbr_parliament.py", "us_congress.py", "postprocess.py", "biorxiv.py"):
            subprocess.run([sys.executable, str(SOURCE / script)], cwd=work, env=env, check=True)
        for country in ("ca", "gbr", "us"):
            with (work / "result" / country / f"{stamp}.json").open(encoding="utf-8") as stream:
                if not isinstance(json.load(stream), list):
                    raise ValueError(f"Invalid {country} collection output")
    files = monthly_files(work, stamp)
    if args.collect_only:
        for path, _ in files:
            print(f"Validated {validate(path)} records: {path}")
    else:
        publish(api, files)


if __name__ == "__main__":
    main()
