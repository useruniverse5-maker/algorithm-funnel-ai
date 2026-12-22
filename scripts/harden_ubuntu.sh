#!/usr/bin/env bash
# ==============================================================================
# Ubuntu 24.04 LTS Production Hardening Script (Zero Trust / Defense in Depth)
# Usage: sudo ADMIN_IP="x.x.x.x" bash scripts/harden_ubuntu.sh
# ==============================================================================
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Ejecuta este script como root (sudo)." >&2
  exit 1
fi

ADMIN_IP="${ADMIN_IP:-}"
if [[ -z "${ADMIN_IP}" ]]; then
  # Fallback: detect current SSH client IP if running over SSH
  if [[ -n "${SSH_CLIENT:-}" ]]; then
    ADMIN_IP="${SSH_CLIENT%% *}"
  fi
fi

if [[ -z "${ADMIN_IP}" ]]; then
  echo "[ERROR] Debes definir ADMIN_IP (tu IP pública actual) para restringir SSH en UFW." >&2
  echo "Ejemplo: sudo ADMIN_IP=1.2.3.4 bash scripts/harden_ubuntu.sh" >&2
  exit 1
fi

if ! [[ "${ADMIN_IP}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?$ ]]; then
  echo "[ERROR] ADMIN_IP no tiene formato IPv4/CIDR válido: ${ADMIN_IP}" >&2
  exit 1
fi

echo "==> [1/8] Actualizando paquetes del sistema..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get upgrade -y
apt-get install -y --no-install-recommends \
  ca-certificates \
  curl \
  gnupg \
  lsb-release \
  ufw \
  fail2ban \
  unattended-upgrades \
  apt-listchanges \
  unzip \
  git \
  openssl

echo "==> [2/8] Configurando parches automáticos de seguridad (unattended-upgrades)..."
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Download-Upgradeable-Packages "1";
APT::Periodic::AutocleanInterval "7";
APT::Periodic::Unattended-Upgrade "1";
EOF

cat >/etc/apt/apt.conf.d/51unattended-upgrades-hardening <<'EOF'
Unattended-Upgrade::Allowed-Origins {
    "${distro_id}:${distro_codename}";
    "${distro_id}:${distro_codename}-security";
    "${distro_id}ESMApps:${distro_codename}-apps-security";
    "${distro_id}ESM:${distro_codename}-infra-security";
};
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";
EOF
systemctl enable --now unattended-upgrades

echo "==> [3/8] Configurando Swap de 2 GB para estabilidad..."
if ! swapon --show | grep -q "/swapfile"; then
  if [[ ! -f /swapfile ]]; then
    fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    chmod 600 /swapfile
    mkswap /swapfile
  fi
  swapon /swapfile
  if ! grep -q "^/swapfile " /etc/fstab; then
    echo "/swapfile none swap sw 0 0" >> /etc/fstab
  fi
fi

cat >/etc/sysctl.d/99-hardening.conf <<'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
net.ipv4.tcp_syncookies=1
net.ipv4.conf.all.rp_filter=1
net.ipv4.conf.default.rp_filter=1
net.ipv4.conf.all.accept_redirects=0
net.ipv4.conf.default.accept_redirects=0
net.ipv4.conf.all.send_redirects=0
net.ipv4.conf.all.accept_source_route=0
net.ipv6.conf.all.accept_redirects=0
net.ipv6.conf.default.accept_redirects=0
EOF
sysctl --system >/dev/null

echo "==> [4/8] Instalando Docker Engine oficial + Compose Plugin..."
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
    $(. /etc/os-release && echo "${VERSION_CODENAME}") stable" \
    >/etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
if id -u ubuntu >/dev/null 2>&1; then
  usermod -aG docker ubuntu
fi

echo "==> [5/8] Instalando AWS CLI v2 (para backups cifrados a S3)..."
if ! command -v aws >/dev/null 2>&1; then
  ARCH="$(uname -m)"
  if [[ "${ARCH}" == "aarch64" ]]; then
    AWS_ZIP_URL="https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip"
  else
    AWS_ZIP_URL="https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip"
  fi
  TMP_DIR="$(mktemp -d)"
  curl -fsSL "${AWS_ZIP_URL}" -o "${TMP_DIR}/awscliv2.zip"
  unzip -q "${TMP_DIR}/awscliv2.zip" -d "${TMP_DIR}"
  "${TMP_DIR}/aws/install" --update
  rm -rf "${TMP_DIR}"
fi

echo "==> [6/8] Endureciendo SSH (/etc/ssh/sshd_config.d/99-hardening.conf)..."
cat >/etc/ssh/sshd_config.d/99-hardening.conf <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
ChallengeResponseAuthentication no
PubkeyAuthentication yes
AuthenticationMethods publickey
PermitEmptyPasswords no
MaxAuthTries 3
MaxSessions 4
LoginGraceTime 30
X11Forwarding no
AllowAgentForwarding no
AllowTcpForwarding no
ClientAliveInterval 300
ClientAliveCountMax 2
EOF
sshd -t
systemctl reload ssh || systemctl restart ssh

echo "==> [7/8] Configurando UFW (solo 80/443 público y 22 desde ${ADMIN_IP})..."
ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw allow 80/tcp comment "Caddy HTTP/ACME"
ufw allow 443/tcp comment "Caddy HTTPS"
ufw allow 443/udp comment "Caddy HTTP/3 QUIC"
ufw allow from "${ADMIN_IP}" to any port 22 proto tcp comment "SSH restricted to Admin IP"
ufw --force enable
ufw status verbose

echo "==> [8/8] Configurando Fail2ban (SSH + escaneos HTTP agresivos)..."
cat >/etc/fail2ban/filter.d/caddy-badbots.conf <<'EOF'
[Definition]
failregex = ^.*"remote_ip":"<HOST>".*"status":(400|401|403|404|429).*$
ignoreregex = ^.*"uri":"/(favicon\.ico|robots\.txt|healthz)".*$
EOF

cat >/etc/fail2ban/jail.local <<EOF
[DEFAULT]
bantime = 1h
findtime = 10m
maxretry = 5
backend = systemd
ignoreip = 127.0.0.1/8 ::1 ${ADMIN_IP}

[sshd]
enabled = true
port = ssh
maxretry = 3
bantime = 24h
findtime = 15m

[caddy-badbots]
enabled = false
filter = caddy-badbots
logpath = /var/lib/docker/containers/*/*-json.log
maxretry = 40
findtime = 2m
bantime = 1h
EOF

systemctl enable --now fail2ban
systemctl restart fail2ban

install -d -m 750 -o ubuntu -g ubuntu /opt/algorithm

echo "==> Hardening completado exitosamente."
echo "    - SSH endurecido (solo llave pública, PermitRootLogin no, MaxAuthTries 3)"
echo "    - UFW activo (80/443 público, 22 restringido a ${ADMIN_IP})"
echo "    - Fail2ban y unattended-upgrades activos"
echo "    - Docker Engine + Compose + AWS CLI v2 instalados"
echo "    - Swap 2 GB configurada"
