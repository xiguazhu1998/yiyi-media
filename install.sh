#!/usr/bin/env bash
# YiYi Media v3（DISTRIBUTED / 四角色同机）一键部署 —— 镜像 load 模式
#   bash install.sh            # 载入镜像 → 起授权中心 → 起四角色 → 建管理员
#   bash install.sh --no-admin
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
SKIP_ADMIN=0
[ "${1:-}" = "--no-admin" ] && SKIP_ADMIN=1

echo "== 1) 拉取预构建镜像（ghcr.ioxiguazhu1998）"
for svc in license-agent config user media gateway frontend; do
  printf '   pull yiyi-media-%s... ' "$svc"
  docker pull "ghcr.io/xiguazhu1998/yiyi-media-$svc:2026.11.29" >/dev/null 2>&1 && echo ok || echo FAIL
done

echo "== 2) 授权中心（DISTRIBUTED / 19444）"
docker rm -f yiyi-v3-license >/dev/null 2>&1 || true
docker build -q -t yiyi-free/license-center:local license-center >/dev/null
docker run -d --name yiyi-v3-license --restart unless-stopped \
  -p 127.0.0.1:19444:19443 -e PORT=19443 -e EDITION=DISTRIBUTED \
  -v "$ROOT/keys:/keys:ro" yiyi-free/license-center:local >/dev/null
sleep 3
curl -fsS -m 5 http://127.0.0.1:19444/api/v1/public-keys >/dev/null && echo "   授权中心 OK"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
IP="${IP:-127.0.0.1}"

echo "== 3) control 角色"
cd "$ROOT/roles/control"
[ -f .env ] || cp .env.example .env
chmod 600 .env
python3 - "$PWD/.env" "$IP" <<'PY'
import io,re,sys
p,ip=sys.argv[1],sys.argv[2]
s=io.open(p,encoding="utf-8").read()
def setv(k,v):
    global s
    pat=re.compile(rf"^{re.escape(k)}=.*$",re.M)
    s=pat.sub(f"{k}={v}",s) if pat.search(s) else s+f"\n{k}={v}\n"
for k,v in [("YIYI_DEPLOY_ROLE","control"),("YIYI_SERVER_HOST",ip),("YIYI_PUBLIC_HOST",ip),
            ("YIYI_USER_HOST",ip),("YIYI_LICENSE_SERVER_URL","http://127.0.0.1:19444"),
            ("YIYI_DB_MODE","bundled"),("YIYI_DB_PORT","15432"),
            ("YIYI_REDIS_MODE","bundled"),("YIYI_REDIS_PORT","16379"),
            ("YIYI_INFRA_BIND_HOST",ip)]:
    setv(k,v)
io.open(p,"w",encoding="utf-8").write(s)
PY
./install.sh || echo "   control 健康检查未全绿，继续（租约可能还在生成）"
set -a; . ./.env; set +a

echo "== 4) 生成并分发 join.env"
cd "$ROOT/roles/control"
{
  for k in YIYI_DB_HOST YIYI_REDIS_HOST YIYI_CONFIG_HOST YIYI_USER_HOST \
           YIYI_DB_USER YIYI_DB_PASSWORD YIYI_REDIS_PASSWORD YIYI_SERVICE_TOKEN YIYI_NODE_TOKEN \
           YIYI_LICENSE_CLUSTER_TOKEN YIYI_LICENSE_SERVER_URL YIYI_LICENSE_SYNC_URL \
           YIYI_DB_MODE YIYI_DB_PORT YIYI_REDIS_MODE YIYI_REDIS_PORT \
           YIYI_SETUP_TOKEN YIYI_MFA_SECRET_KEY YIYI_MFA_SECRET_KEY_PREVIOUS; do
    v="$(grep -E "^${k}=" .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
    printf '%s=%s\n' "$k" "$v"
  done
} > join.env
chmod 600 join.env
cp config/cluster-relay.crt cluster-relay.crt 2>/dev/null || true
chmod 644 cluster-relay.crt 2>/dev/null || true

echo "== 5) user / media / edge"
MFA="$(grep -E '^YIYI_MFA_SECRET_KEY=' .env | cut -d= -f2-)"
SETUP="$(grep -E '^YIYI_SETUP_TOKEN=' .env | cut -d= -f2-)"
declare -A PORTS=( [user]=18090 [media]=18091 [edge]=18092 )
for r in user media edge; do
  D="$ROOT/roles/$r"
  cp join.env cluster-relay.crt "$D/"
  chmod 600 "$D/join.env"
  [ -f "$D/.env" ] || cp "$D/.env.example" "$D/.env"
  python3 - "$D/.env" "$r" "$IP" "$MFA" "$SETUP" <<'PY'
import io,re,sys
p,role,ip,mfa,setup=sys.argv[1:6]
s=io.open(p,encoding="utf-8").read()
def setv(k,v):
    global s
    pat=re.compile(rf"^{re.escape(k)}=.*$",re.M)
    s=pat.sub(f"{k}={v}",s) if pat.search(s) else s+f"\n{k}={v}\n"
for k,v in [("YIYI_DEPLOY_ROLE",role),("YIYI_SERVER_HOST",ip),("YIYI_PUBLIC_HOST",ip),
            ("YIYI_MFA_SECRET_KEY",mfa),("YIYI_SETUP_TOKEN",setup)]:
    setv(k,v)
io.open(p,"w",encoding="utf-8").write(s)
PY
  ( cd "$D" && ./install.sh ) 2>&1 | tail -6 || echo "   $r 健康检查未全绿"
done

echo "== 6) 等待就绪"
for _ in $(seq 1 40); do
  if curl -fsS -m 3 "http://127.0.0.1:18080/api/license/status" >/dev/null 2>&1; then break; fi
  sleep 5
done
echo -n "   授权: "; curl -sS -m 6 http://127.0.0.1:18085/api/license/status || true; echo

if [ "$SKIP_ADMIN" = 0 ]; then
  echo "== 7) 创建管理员 admin/admin"
  T="$(cat "$ROOT/roles/user/.setup-token" 2>/dev/null || true)"
  code="$(curl -sS -o /tmp/.yiyi_v3_setup.json -w '%{http_code}' -m 20 \
    -X POST "http://127.0.0.1:18080/api/auth/setup/init" \
    -H 'Content-Type: application/json' -H "X-YiYi-Setup-Token: $T" \
    -d '{"username":"admin","password":"admin","email":"dev@example.com","remark":"","avatarUrl":null,"enabled":true,"isAdmin":true,"allowDownload":true,"expiresAt":null,"mediaLibraries":[],"bandwidthLimitKbps":null,"maxConcurrentStreams":null,"webPlayerEnabled":true,"oneOneFivePlaybackMode":null,"cloudPlaybackModes":{},"cloudPlaybackPolicy":{}}')"
  case "$code" in
    201) echo "   已创建 admin / admin" ;;
    409) echo "   已存在管理员，跳过" ;;
    *)   echo "   返回 $code：$(head -c 160 /tmp/.yiyi_v3_setup.json)" ;;
  esac
fi

echo
echo "== 完成"
echo "   网页： http://$IP:18080   账号 admin / admin"
echo "   端口： 18080 frontend / 18082 user / 18083 media / 18085 config / 18086 gateway"
echo "   容器： docker ps --format '{{.Names}} {{.Status}}' | grep yiyi-v3"
