#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
U=src
O="${PAHALA_DATA:?请先指定 PAHALA_DATA}"/原笔画纠错-20261215
(cd "$PAHALA_DATA" && sha256sum --quiet -c "$OLDPWD/scripts/pahala.sha256")
out=$(mktemp -d)
echo "复算目录 $out"
python3 "$U/check_evidence.py" -v
for stage in raw_page:初查 inspect_raw:实跑 residual_view:补查 portdesk:量距 reconsider:重测; do
  file=${stage%:*}
  label=${stage#*:}
  python3 "$U/$file.py" "$out/$label" "$O/响应" > "$out/$label.log"
  diff -qr "$out/$label" "$O/$label"
  echo "$label 视图、提交、复查和结果一致"
done
python3 "$U/judge.py" "$out" "$O" 实跑 补查 量距 重测
python3 "$U/contrast.py" "$out" "$O"
diff "$out/归因.json" "$O/归因.json"
diff "$out/核验.json" "$O/核验.json"
diff "$out/事后扫描.json" "$O/事后扫描.json"
python3 "$U/viewer.py" "$out" "$O"
diff -qr "$out/交付" "$O/交付"
diff "$out/index.html" "$O/index.html"
echo '全部实跑与核验复算一致。'
