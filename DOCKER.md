# Monthly dataset collector

Build locally: `docker build --platform linux/amd64 -t fl-llm-uploader .`

The image collects US, UK, Canada and bioRxiv for the previous UTC calendar month, or for explicit YEAR and MONTH. It keeps the original monthly filenames and skips existing Hub files without overwriting.

Set HF_TOKEN (Hub dataset write access) and GOVINFO_API_KEY (GovInfo API key) in the shell or scheduler secret store. Neither is built into the image. Create a host directory writable by container UID 10001 if you want persistent outputs:
```bash
mkdir -p runs
# Linux: sudo chown 10001:10001 runs
docker run --rm -it --platform linux/amd64 \
  -e HF_TOKEN -e GOVINFO_API_KEY -e YEAR=2026 -e MONTH=4 \
  -v "$PWD/runs:/work" yigezhu/fl_llm_data_uploader:latest
```
Omit YEAR and MONTH for the previous month. Use --collect-only to collect without a Hub token, or --upload-only /work/run-YYYY-MM-... with YEAR/MONTH to retry a completed run without recollecting. Mount /work to retain output after container exit. Verify collection completeness before publishing; collectors rely on external source APIs and historical parsing logic.

GitHub Actions builds and smoke-tests on the feature branch and pull requests. After merging into main, it publishes the tested image to Docker Hub if repository Actions secrets DOCKERHUB_USERNAME and DOCKERHUB_TOKEN are configured. No real collection or uploads run in CI. The old GovInfo key previously committed to the repo should be rotated.


## Empty data and retries

Every component (Canada, UK, US, and bioRxiv) must return a valid JSON array. A
successful but unexpectedly empty component is collected again, up to three
attempts, with 60s and 120s waits. Other successful components are not repeated.
Transient HTTP requests in Canada, US and bioRxiv use up to five attempts;
authentication and other non-retryable request failures stop the run. The UK
HTTP retry implementation is tracked separately in PR #2.

An empty collection is not assumed to be a recess. After independently checking
the official sitting calendar or source records, authorize only that collector
and exact month, with a reason. For example (illustrative; verify before use):

```bash
docker run --rm -it --platform linux/amd64 \
  -e GOVINFO_API_KEY -e YEAR=2026 -e MONTH=8 \
  -v "$PWD/runs:/work" yigezhu/fl_llm_data_uploader:latest \
  --collect-only \
  --allow-empty '2026-08:ca=Verified House of Commons summer adjournment' \
  --allow-empty '2026-08:gbr=Verified House of Commons summer recess'
```

Supported collector names are ca, gbr, us and bio. Supply one flag per exception.
An exception does not authorize a failed process, a missing or malformed file, or
wrong-country/month records. It applies only to a successfully produced empty
array. No exception is needed for an ordinary nonempty run.

The combined congressional file must exactly equal the three validated country
files. Both upload files are validated before publishing. Successful runs have
a collection-complete.json receipt with file hashes. Upload-only requires this
receipt and the same month and expected-empty rules; pre-upgrade or incomplete
runs must be recollected. Existing Hugging Face files are still never overwritten.
These checks detect entirely empty components, not every possible partial
upstream omission.
