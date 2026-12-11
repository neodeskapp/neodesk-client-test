#!/usr/bin/env bash
# wazuh-stack.sh prepare <version> <address> <out dir> <password file>
# wazuh-stack.sh filebeat
#
# The Linux half of win-desktop-wazuh's Wazuh, in the WSL1 Ubuntu of a
# Windows runner (GitHub runs no Linux containers there): the manager and
# Filebeat. The indexer is OpenSearch running natively on Windows (Java
# under WSL1 starved the runner until it was lost); WSL1 shares the
# runner's network, so Filebeat reaches it at 127.0.0.1:9200.
#
# prepare installs the manager and Filebeat, makes a CA and the
# certificates of the manager's API, the indexer, its admin and Filebeat,
# copies the indexer's into <out dir> for Windows, starts the manager and
# configures Filebeat with the indexer's admin login from <password
# file> (never on a command line, in no output). filebeat starts it once
# the indexer runs and waits for Wazuh's alerts template.
#
# The manager's API keeps the package's own admin login (wazuh): only this
# runner reaches it. The daemons stay up when the script ends.
set -euo pipefail

phase="${1:?prepare or filebeat}"
shift
certs=/root/wazuh-certs

ready() {
    local what="$1" seconds="$2"
    shift 2
    local end=$((SECONDS + seconds))
    until "$@" >/dev/null 2>&1; do
        if [ "$SECONDS" -ge "$end" ]; then
            echo "$what not ready after ${seconds}s" >&2
            return 1
        fi
        sleep 3
    done
    echo "$what ready after $SECONDS s"
}

if [ "$phase" = filebeat ]; then
    filebeat test output >/dev/null
    setsid nohup filebeat >/var/log/filebeat-stdout.log 2>&1 < /dev/null &
    password="$(cat /root/indexer-password)"
    ready "the wazuh-alerts template" 300 curl -sf --cacert "$certs/root-ca.pem" -u "admin:$password" https://127.0.0.1:9200/_template/wazuh
    echo "filebeat started"
    exit 0
fi

version="${1:?version}"
address="${2:?address}"
out="${3:?out dir}"
pwfile="${4:?password file}"

cd /tmp
base=https://packages.wazuh.com/4.x/apt/pool/main
curl -fsSL -o wazuh-manager.deb "$base/w/wazuh-manager/wazuh-manager_${version}-1_amd64.deb"
curl -fsSL -o filebeat.deb "$base/f/filebeat/filebeat-oss-7.10.2-amd64.deb"
if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ./wazuh-manager.deb ./filebeat.deb > /tmp/apt.log 2>&1; then
    tail -n 40 /tmp/apt.log >&2
    exit 1
fi
rm -f wazuh-manager.deb filebeat.deb
echo "packages installed"

# Certificates: one CA; the indexer's for <address> and loopback, its
# admin's, Filebeat's and the manager API's
rm -rf "$certs"
install -d -m 0700 "$certs"
openssl req -x509 -new -newkey rsa:2048 -nodes -keyout "$certs/root-ca-key.pem" -out "$certs/root-ca.pem" \
    -days 2 -sha256 -subj "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=NeoDesk e2e Wazuh root" 2>/dev/null
cert() {
    local name="$1" subject="$2" san="$3"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$certs/$name-key.pem" 2>/dev/null
    openssl req -new -key "$certs/$name-key.pem" -subj "$subject" -out "$certs/$name.csr"
    printf 'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth,clientAuth\n%s\n' \
        "${san:+subjectAltName=$san}" > "$certs/$name.ext"
    openssl x509 -req -in "$certs/$name.csr" -CA "$certs/root-ca.pem" -CAkey "$certs/root-ca-key.pem" -CAcreateserial \
        -days 2 -sha256 -extfile "$certs/$name.ext" -out "$certs/$name.pem" 2>/dev/null
    rm -f "$certs/$name.csr" "$certs/$name.ext"
}
cert admin "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=admin" ""
cert indexer "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=wazuh.indexer" "DNS:wazuh.indexer,IP:$address,IP:127.0.0.1"
cert filebeat "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=wazuh.manager" "DNS:wazuh.manager,IP:$address,IP:127.0.0.1"
cert api "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=wazuh.manager" "IP:$address,IP:127.0.0.1"
rm -f "$certs/root-ca-key.pem"
for f in root-ca.pem indexer.pem indexer-key.pem admin.pem admin-key.pem; do
    cp "$certs/$f" "$out/$f"
done
install -m 0600 "$pwfile" /root/indexer-password

# The manager: its API's certificate, debug lines of analysisd, and what
# the test doesn't need off (the vulnerability feed is gigabytes)
d=/var/ossec/api/configuration/ssl
install -d "$d"
install -o wazuh -g wazuh -m 0400 "$certs/api.pem" "$d/server.crt"
install -o wazuh -g wazuh -m 0400 "$certs/api-key.pem" "$d/server.key"
printf 'analysisd.debug=1\nmonitord.rotate_log=0\n' >> /var/ossec/etc/local_internal_options.conf
perl -0pi -e 's|(<remote>.*?<protocol>)tcp(</protocol>)|${1}tcp,udp${2}|s' /var/ossec/etc/ossec.conf
perl -0pi -e 's|(<vulnerability-detection>\s*<enabled>)yes|${1}no|; s|(<indexer>\s*<enabled>)yes|${1}no|; s|(<sca>\s*<enabled>)yes|${1}no|; s|(<wodle name="syscollector">\s*<disabled>)no|${1}yes|; s|(<syscheck>\s*<disabled>)no|${1}yes|; s|(<rootcheck>\s*<disabled>)no|${1}yes|' /var/ossec/etc/ossec.conf
/var/ossec/bin/wazuh-control start >/dev/null 2>&1 || true
echo "manager started"

# Filebeat, which ships the manager's alerts.json to the indexer
install -d -m 0500 /etc/filebeat/certs
install -m 0400 "$certs/root-ca.pem" /etc/filebeat/certs/root-ca.pem
install -m 0400 "$certs/filebeat.pem" /etc/filebeat/certs/filebeat.pem
install -m 0400 "$certs/filebeat-key.pem" /etc/filebeat/certs/filebeat-key.pem
curl -fsSL -o /etc/filebeat/wazuh-template.json "https://raw.githubusercontent.com/wazuh/wazuh/v${version}/extensions/elasticsearch/7.x/wazuh-template.json"
curl -fsSL https://packages.wazuh.com/4.x/filebeat/wazuh-filebeat-0.4.tar.gz | tar -xz -C /usr/share/filebeat/module
cat > /etc/filebeat/filebeat.yml <<'YML'
output.elasticsearch:
  hosts: ["127.0.0.1:9200"]
  protocol: https
  username: ${username}
  password: ${password}
  ssl.certificate_authorities: ["/etc/filebeat/certs/root-ca.pem"]
  ssl.certificate: "/etc/filebeat/certs/filebeat.pem"
  ssl.key: "/etc/filebeat/certs/filebeat-key.pem"
setup.template.json.enabled: true
setup.template.json.path: /etc/filebeat/wazuh-template.json
setup.template.json.name: wazuh
setup.ilm.overwrite: true
setup.ilm.enabled: false
filebeat.modules:
  - module: wazuh
    alerts:
      enabled: true
    archives:
      enabled: false
logging.level: info
logging.to_files: true
logging.files:
  path: /var/log/filebeat
  name: filebeat
YML
chmod 0600 /etc/filebeat/filebeat.yml
filebeat keystore create --force >/dev/null
printf '%s' admin | filebeat keystore add username --stdin --force >/dev/null
filebeat keystore add password --stdin --force < /root/indexer-password >/dev/null
echo "filebeat configured"
