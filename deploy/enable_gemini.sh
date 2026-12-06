#!/bin/bash
# Run on the instance (as root via SSM). Reads the Gemini key from S3, picks a working Flash model,
# writes both into .env, restarts the dashboard and runs one test question. Never prints the key.
set -u
cd /home/ubuntu/fraudlens
aws s3 cp s3://fraudlens-2026-grp/updates/k.env /tmp/k.env --region ap-southeast-2 --only-show-errors || { echo NO_KEY_FILE; exit 1; }
K=$(sed -n 's/^GOOGLE_API_KEY=//p' /tmp/k.env | tr -d '\r\n ')
rm -f /tmp/k.env
[ -n "$K" ] || { echo EMPTY_KEY; exit 1; }
sudo -u ubuntu .venv/bin/pip install -q langchain-google-genai >/dev/null 2>&1 && echo PIP_OK
M=$(curl -s "https://generativelanguage.googleapis.com/v1beta/models?key=$K&pageSize=200" | python3 -c '
import json,sys
d=json.load(sys.stdin)
if "error" in d: print("ERR:"+d["error"].get("message","")[:120]); sys.exit()
ok=[m["name"].split("/")[1] for m in d.get("models",[]) if "generateContent" in m.get("supportedGenerationMethods",[])]
f=[n for n in ok if "flash" in n and "lite" not in n and "image" not in n and "tts" not in n and "audio" not in n and "live" not in n]
stable=[n for n in f if "preview" not in n and "exp" not in n]
pick=(sorted(stable) or sorted(f) or ok or [""])[-1]
print(pick)')
echo "MODEL=$M"
case "$M" in ERR:*|"") echo KEY_REJECTED; exit 1;; esac
sed -i '/^GOOGLE_API_KEY=/d;/^FRAUDLENS_GEMINI_MODEL=/d' .env
printf 'GOOGLE_API_KEY=%s\nFRAUDLENS_GEMINI_MODEL=%s\n' "$K" "$M" >> .env
chown ubuntu:ubuntu .env; chmod 600 .env
systemctl restart fraudlens
sudo -u ubuntu bash -c 'set -a; source .env; set +a; timeout 90 .venv/bin/python -c "
from agent import graph as G
print(\"PROVIDER\", G.llm_provider(), G.llm_model_name())
r = G.ask(\"How many reviewers were flagged, and which rule fires most often?\")
print(\"ANSWER:\", str(r.get(\"answer\", r))[:600])
"' 2>&1 | grep -v -i "warn" | tail -n 15
sleep 5; curl -s -o /dev/null -w "HTTP_%{http_code}\n" localhost:8501
