#!/usr/bin/env bash
# Chép 4 package (mission_manager, navigation_client, robot_bringup, voice_person_perception)
# từ repo cá nhân sang repo nhóm, đúng thư mục của từng package (tìm theo package.xml),
# cập nhật CI, commit rồi đẩy nhánh. Không đụng docs/interfaces.md và destinations.yaml
# của nhóm.
#
#   bash scripts/sync_team_repo.sh                      # mặc định bên dưới
#   bash scripts/sync_team_repo.sh <repo cá nhân> <repo nhóm> <nhánh>
#   DRY=1 bash scripts/sync_team_repo.sh                # chỉ xem sẽ chép gì, không commit
set -euo pipefail

SRC=${1:-$HOME/ros2_ws/src/tb4_voicenav}
TEAM=${2:-$HOME/tb4-hri-delivery}
BRANCH=${3:-feature/duc-integration}
PKGS="mission_manager navigation_client robot_bringup voice_person_perception"

[ -d "$SRC/.git" ] || { echo "Không thấy repo cá nhân: $SRC"; exit 1; }
[ -d "$TEAM/.git" ] || { echo "Không thấy repo nhóm: $TEAM"; exit 1; }

echo "== Cập nhật repo cá nhân"
git -C "$SRC" pull --ff-only

echo "== Repo nhóm: nhánh $BRANCH, nhận main mới nhất"
cd "$TEAM"
if [ -n "$(git status --porcelain)" ]; then
  echo "Repo nhóm còn thay đổi chưa commit, xử lý trước:"; git status --short; exit 1
fi
git fetch origin
git switch "$BRANCH" 2>/dev/null || git switch -c "$BRANCH" origin/main
git pull --ff-only origin "$BRANCH" || true
git merge --no-edit origin/main            # dừng ở đây nếu xung đột

ci_args=()
for pkg in $PKGS; do
  dst=$(grep -l "<name>$pkg</name>" $(find . -name package.xml -not -path './.git/*' \
        -not -path './build/*' -not -path './install/*') 2>/dev/null | head -n 2 || true)
  n=$(printf '%s\n' "$dst" | grep -c . || true)
  if [ "$n" != 1 ]; then
    echo "Package $pkg: thấy $n chỗ trong repo nhóm ($dst). Dừng lại, hỏi trước khi chép."
    exit 1
  fi
  dir=$(dirname "$dst"); dir=${dir#./}
  echo "== $pkg -> $dir"
  rsync -a ${DRY:+--dry-run --itemize-changes} \
    --exclude '__pycache__' --exclude '.pytest_cache' --exclude '*.pyc' \
    --exclude 'config/destinations.yaml' \
    "$SRC/$pkg/" "$dir/"
  ci_args+=("$pkg=$dir")
done

# README.md + requirements.txt gốc của repo cá nhân là README/requirements của voice package
# trong repo nhóm; hướng dẫn cho người mới ở thư mục gốc repo nhóm
voice_dir=$(printf '%s\n' "${ci_args[@]}" | sed -n 's/^voice_person_perception=//p')
for pair in "README.md:$voice_dir/README.md" "requirements.txt:$voice_dir/requirements.txt" \
            "AGENTS.md:AGENTS.md" "HUONG_DAN_CHAY.md:HUONG_DAN_CHAY.md" "docs/HRI_DANH_GIA.md:docs/HRI_DANH_GIA.md"; do
  from=${pair%%:*}; to=${pair#*:}
  echo "== $from -> $to"
  [ -n "${DRY:-}" ] || { mkdir -p "$(dirname "$to")"; cp "$SRC/$from" "$to"; }
done

# scripts người dùng chạy (robot_audio.sh, dinh_vi_tren_dock.sh, ...): tự tìm package trong repo
for f in "$SRC"/scripts/*.sh; do
  name=$(basename "$f")
  [ "$name" = sync_team_repo.sh ] && continue
  echo "== scripts/$name"
  [ -n "${DRY:-}" ] || { mkdir -p scripts; cp "$f" "scripts/$name"; chmod +x "scripts/$name"; }
done

echo "== CI: .github/workflows/ci.yml (đường dẫn theo repo nhóm)"
if [ -z "${DRY:-}" ]; then
  mkdir -p .github/workflows
  python3 - "$SRC/.github/workflows/ci.yml" .github/workflows/ci.yml "${ci_args[@]}" <<'EOF'
import re, sys
src, dst, pairs = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(src, encoding='utf-8').read()
for pair in pairs:
    name, path = pair.split('=', 1)
    text = re.sub(r'(?<![\w/])' + re.escape(name) + r'(?![\w/])', path, text)
open(dst, 'w', encoding='utf-8').write(text)
EOF
  grep -n "flake8 --max\|for p in" .github/workflows/ci.yml
fi

if [ -n "${DRY:-}" ]; then
  echo "DRY=1: chưa chép gì."; exit 0
fi

git add -A
# .gitignore của repo nhóm có thể chặn *.pt; file này (mô hình vật cấm) phải đi cùng
model="$voice_dir/config/banned_yolo.pt"
[ ! -f "$model" ] || git add -f "$model"
if git diff --cached --quiet; then
  echo "Không có gì mới để đẩy."; exit 0
fi
git status --short
REV=$(git -C "$SRC" rev-parse --short HEAD)
git -c user.name="Hiep-h" -c user.email="hiepga05102005@gmail.com" commit -q \
  -m "sync: HRI từ Tb4_VoiceNav $REV"
git push origin "$BRANCH"
echo "Xong: đã đẩy $BRANCH. Nhắn Claude \"merge đi\" để tạo PR vào main."
