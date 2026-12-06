#!/bin/bash
# Run on the instance (root via SSM). Tries each Gemini model with a tiny request and keeps
# the first one that the free tier actually serves. Never prints the key.
cd /home/ubuntu/fraudlens
K=$(sed -n 's/^GOOGLE_API_KEY=//p' .env | tr -d '\r\n ')
[ -n "$K" ] || { echo NO_KEY; exit 1; }
API=https://generativelanguage.googleapis.com/v1beta
CANDS=$(curl -s "$API/models?key=$K&pageSize=200" | python3 -c '
import json,sys
d=json.load(sys.stdin)
ok=[m["name"].split("/")[1] for m in d.get("models",[]) if "generateContent" in m.get("supportedGenerationMethods",[])]
bad=("image","tts","audio","live","embed","omni","robotics","computer","nano","learnlm","aqa")
ok=[n for n in ok if not any(b in n for b in bad)]
def rank(n):
    return (0 if "flash" in n and "lite" not in n else 1 if "flash" in n else 2 if "gemma" not in n else 3,
            1 if ("preview" in n or "exp" in n) else 0, [-ord(c) for c in n])
print(" ".join(sorted(ok, key=rank)))')
echo "CANDIDATES: $CANDS" | cut -c1-400
M=""
for n in $CANDS; do
  code=$(curl -s -o /tmp/g.json -w "%{http_code}" -H "Content-Type: application/json" \
    -d '{"contents":[{"parts":[{"text":"Say OK"}]}]}' "$API/models/$n:generateContent?key=$K")
  echo "try $n -> $code"
  if [ "$code" = "200" ]; then M=$n; break; fi
done
rm -f /tmp/g.json
[ -n "$M" ] || { echo NO_MODEL_WITH_FREE_QUOTA; exit 1; }
sed -i '/^FRAUDLENS_GEMINI_MODEL=/d' .env
echo "FRAUDLENS_GEMINI_MODEL=$M" >> .env
chown ubuntu:ubuntu .env; chmod 600 .env
systemctl restart fraudlens
sudo -u ubuntu bash -c 'set -a; source .env; set +a; timeout 120 .venv/bin/python -c "
from agent import graph as G
print(\"PROVIDER\", G.llm_provider(), G.llm_model_name())
r = G.ask(\"How many reviewers were flagged, and which rule fires most often?\")
print(\"TOOLS:\", [c[\"tool\"] for c in r.get(\"tool_calls\", [])])
print(\"ANSWER:\", str(r.get(\"answer\"))[:700])
"' 2>&1 | grep -v -i "warn" | tail -n 12
sleep 3; curl -s -o /dev/null -w "HTTP_%{http_code}\n" localhost:8501
