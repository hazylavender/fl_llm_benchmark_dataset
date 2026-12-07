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
