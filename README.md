# GA6 free night-chart agent (IITM TDS, Sep 2026)

This standalone agent **checks the signed GA6 status endpoint every 30 seconds**, opens the chart in Chromium when available, attempts to extract exact D01–D12 revenue values, then atomically commits the three required files (`README.md`, `report.json`, `extract.txt`) and submits a full-commit permalink to the course grader.

It uses **zero paid AI APIs**: Python, Playwright, offline Tesseract OCR and GitHub's public-repository API. Results cannot be guaranteed without testing the actual user's live chart and their GitHub permissions. Unreadable digits are skipped rather than guessed; partial marks are possible.

## Security principles

- Never paste the `quizSign` chart URL, GitHub PAT or `.env` into a public repository, a chat, screenshots, or logs.
- `configure.py` prompts for secrets without echoing input and protects `.env` with permissions `600`.
- The published commit contains only report data and reproducible extraction instructions, not credentials, full authenticated HTML, browser cookies, or private logs.
- The GitHub token should be a fine-grained token limited to a **single public repo**, with **Contents: Read and write** only. After GA6 closes, revoke it.
- Ensure the course permits automation (the assignment explicitly directs students to set up an agent).

## Setup on existing Ubuntu Azure VM

1. Create an **empty public GitHub repository WITH `Add a README file` checked** (to create the first commit). For example, `ga6-night-chart-agent`. The initial README will be replaced in the final submission commit.
2. Generate fine-grained GitHub PAT under Settings > Developer settings > Personal access tokens > Fine-grained tokens. Select only this repo, grant `Contents: Read and write`; keep token private.
3. On your computer, log into the GA6 site. Inspect Question 2's **Open your chart** link on the page. Copy its full URL. It is an authenticated signed link and must stay secret. If the link is hidden, consult `GET_CHART_LINK.md` for a local browser-only method.
4. Copy ZIP to your existing Azure Ubuntu VM and unzip it. This is separate from your existing `~/tds-agent` TDS Project 2 folder.
5. From inside the extracted folder, run:

```bash
bash deploy/install_ubuntu.sh
.venv/bin/python configure.py
bash deploy/enable_service.sh
```

6. Inspect status and logs (no secrets in output):

```bash
sudo systemctl status ga6-night-watcher --no-pager
sudo journalctl -u ga6-night-watcher -n 30 --no-pager
cat state.json
```

Successful idle output should include `Status: chart=closed, saved best=0`. When the chart opens, it attempts extraction every 90 seconds (configurable), and the grader result is logged.

### Stop, restart and troubleshoot

```bash
sudo systemctl stop ga6-night-watcher
sudo systemctl start ga6-night-watcher
sudo systemctl restart ga6-night-watcher
sudo systemctl status ga6-night-watcher --no-pager
sudo journalctl -u ga6-night-watcher -f --no-pager
```

If status reports repeated authentication errors, obtain a fresh official chart link and run `.venv/bin/python configure.py` again, then restart the service. If Chromium is killed due to memory, confirm that your Azure VM's swap is still enabled (`free -h`) and pause memory-heavy Docker containers if safe for your other project. This agent does **not** access or alter the Project 2 folder.

### Dry-run and offline tests

```bash
.venv/bin/python ga6_agent.py --self-test
set -a; source .env; set +a
.venv/bin/python ga6_agent.py --once --dry-run
```

`--dry-run` checks the authenticated status and, only if an active chart exists, extracts data, without publishing or submitting. The official signed URL itself is never written to the repository.

### Free alternative: GitHub Actions

An optional workflow example is in `optional/github-actions/watch.yml`. It can be used in your public repo with the `GA6_QUERY` repository secret and GitHub's built-in `GITHUB_TOKEN` rather than a paid VM. It is less reliable for rapid openings because scheduled GitHub Actions jobs can run late; the workflow installs Chromium at each invocation. Detailed instructions are in `optional/github-actions/README.txt`.

## How the data is extracted

1. Check `/night-chart-status?GA6_QUERY` (account-authorized signed query).
2. Open `/questionData?GA6_QUERY` with Playwright and inspect chart libraries, embedded point objects, JSON responses and D01–D12 buttons.
3. Prefer explicit numeric revenue values. If an exact amount appears as a PNG of digits, decode it and run **offline Tesseract OCR** across multiple preprocessing variants.
4. Cross-check a supplied plotted bucket against the approximate relationship `USD / 5000` documented by previous chart examples. Do not treat the plotted bucket as an exact amount.
5. Reject uncertain values and invalid assignment IDs; only publish plausible integers.
6. Use GitHub Git Tree + Commit + Ref APIs to commit the required 3 files in the **same commit**. Submit the immutable URL `/blob/FULL_SHA/report.json` to `/night-chart-submit`.
7. Recheck grader feedback and retry until the course returns a full mark or the deadline passes.

## Current verification status

- Unit tests and a **mock Chromium chart integration test** are included.
- Real signed chart access, the exact next chart rendering, GitHub token permissions and a live grader submission have **not** been tested in this package. Those require your private credentials and an open chart window.
- This is a functioning baseline, **not a promise of 12/12** on any unknown future chart.

## Deadline

GA6 closes on **20 December 2026 at 23:59 IST**. The watcher stops after the deadline.

## Connected-GitHub setup (when ChatGPT already has your GitHub connection)

Once you create a **new public repository** on github.com/new and add an initial README,
ChatGPT can publish this source package to that repository through the connected GitHub
integration, without asking for any GitHub account credentials in chat. The standalone
Azure VM still requires its own fine-grained repository token, configured only in the
private VM terminal via `configure.py`.

After running `configure.py` on the VM, run this **read-only setup check** before enabling
the service:

```bash
.venv/bin/python preflight.py
```

All 3 checks should pass: authenticated GA6 status, public GitHub repository and local
Chromium/Tesseract. Preflight **does not publish files or submit a report**. If the GitHub
metadata omits write-permission details, preflight prints that as unverified rather than
claiming permission has been established.