# GA6 Night Chart Agent — Azure VM deployment

The private GA6 signed link and your fine-grained GitHub token must never be committed, printed into shared logs, or pasted in chat.

## Requirements
- Ubuntu 24.04 VM with enough free memory/swap for Chromium
- The complete `GA6_Free_Night_Chart_Agent.zip` received in ChatGPT
- A public GitHub repository `22f3001545/ga6-night-chart-agent`

## Transfer from your Windows PowerShell

```powershell
scp -i "C:\path\to\azure-key.pem" "$env:USERPROFILE\Downloads\GA6_Free_Night_Chart_Agent.zip" azureuser@VM_PUBLIC_IP:~/
ssh -i "C:\path\to\azure-key.pem" azureuser@VM_PUBLIC_IP
```

## On Ubuntu

```bash
sudo apt-get update && sudo apt-get install -y unzip
cd ~
unzip -o GA6_Free_Night_Chart_Agent.zip
cd ga6-free-night-agent
bash deploy/install_ubuntu.sh
.venv/bin/python configure.py
.venv/bin/python preflight.py
# Enable ONLY after all three checks pass
bash deploy/enable_service.sh
sudo systemctl is-active ga6-night-watcher
sudo journalctl -u ga6-night-watcher -n 30 --no-pager
```

Set GitHub repo to `22f3001545/ga6-night-chart-agent` in the private configuration prompt. The agent submits only after chart availability is detected. It uses no paid AI APIs. Its offline tests do not certify real-chart accuracy; monitor logs and grader feedback.

## After the deadline

```bash
sudo systemctl disable --now ga6-night-watcher
```

Revoke the temporary GitHub token in GitHub Settings > Developer settings > Personal access tokens.
