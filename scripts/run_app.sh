#!/usr/bin/env bash
# Start the dashboard + chat UI on port 8501.
# Open it from your laptop with an SSH tunnel (safest):
#   ssh -i key.pem -L 8501:localhost:8501 ubuntu@<EC2-public-IP>   then browse http://localhost:8501
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a
exec .venv/bin/streamlit run app/streamlit_app.py --server.port 8501 --server.address 0.0.0.0 --server.headless true
