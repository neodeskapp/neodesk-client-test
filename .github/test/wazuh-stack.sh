#!/usr/bin/env bash
# wazuh-stack.sh <version> <address> <out dir> <password file>
#
# A Wazuh manager, indexer and Filebeat on one Ubuntu without systemd: the
# WSL1 distribution of a Windows runner (win-desktop-wazuh), where GitHub
# runs no Linux containers. NeoDesk reaches the API and the indexer at
# <address> over https, with certificates of a CA made here, and imports
# the alerts Filebeat ships to the indexer.
#
# - The manager's API keeps the package's own admin login (wazuh): only
#   this runner reaches it.
# - The indexer's admin password is read from <password file>, never from
#   the command line, and is in no output of this script.
# - <out dir> gets root-ca.pem, the CA NeoDesk's connection trusts.
#
# The daemons run in the background and stay up when the script ends.
set -euo pipefail

version="${1:?version}"
address="${2:?address}"
out="${3:?out dir}"
pwfile="${4:?password file}"
password="$(cat "$pwfile")"

cd /tmp
base=https://packages.wazuh.com/4.x/apt/pool/main
curl -fsSL -o wazuh-manager.deb "$base/w/wazuh-manager/wazuh-manager_${version}-1_amd64.deb"
curl -fsSL -o wazuh-indexer.deb "$base/w/wazuh-indexer/wazuh-indexer_${version}-1_amd64.deb"
curl -fsSL -o filebeat.deb "$base/f/filebeat/filebeat-oss-7.10.2-amd64.deb"
# WSL1's Ubuntu has a systemctl that can't reach a systemd, and the
# indexer's maintainer scripts run it under set -e: while the packages
# install, systemctl says no service is active and does nothing else, and
# systemd-tmpfiles does nothing
stubs=/usr/local/sbin
cat > "$stubs/systemctl" <<'SH'
#!/bin/sh
case "$1" in is-active|is-enabled) exit 3 ;; esac
exit 0
SH
printf '#!/bin/sh\nexit 0\n' > "$stubs/systemd-tmpfiles"
chmod 0755 "$stubs/systemctl" "$stubs/systemd-tmpfiles"
# apt runs dpkg with a PATH of its own (DPkg::Path): the stand-ins go first in it
if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -qq -o "DPkg::Path=$stubs:/usr/sbin:/usr/bin:/sbin:/bin" \
    ./wazuh-manager.deb ./wazuh-indexer.deb ./filebeat.deb > /tmp/apt.log 2>&1; then
    tail -n 40 /tmp/apt.log >&2
    rm -f "$stubs/systemctl" "$stubs/systemd-tmpfiles"
    exit 1
fi
rm -f "$stubs/systemctl" "$stubs/systemd-tmpfiles" wazuh-manager.deb wazuh-indexer.deb filebeat.deb
echo "packages installed"

# Certificates: one CA; the indexer's for <address> and loopback, its
# admin's, Filebeat's and the manager API's
certs=/root/wazuh-certs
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
cp "$certs/root-ca.pem" "$out/root-ca.pem"

# The indexer
conf=/etc/wazuh-indexer
install -d -o wazuh-indexer -g wazuh-indexer -m 0500 "$conf/certs"
for f in root-ca.pem indexer.pem indexer-key.pem admin.pem admin-key.pem; do
    install -o wazuh-indexer -g wazuh-indexer -m 0400 "$certs/$f" "$conf/certs/$f"
done
cat > "$conf/opensearch.yml" <<YML
network.host: "0.0.0.0"
node.name: "wazuh.indexer"
cluster.name: "wazuh-cluster"
path.data: /var/lib/wazuh-indexer
path.logs: /var/log/wazuh-indexer
discovery.type: single-node
compatibility.override_main_response_version: true
bootstrap.memory_lock: false
plugins.security.ssl.http.pemcert_filepath: $conf/certs/indexer.pem
plugins.security.ssl.http.pemkey_filepath: $conf/certs/indexer-key.pem
plugins.security.ssl.http.pemtrustedcas_filepath: $conf/certs/root-ca.pem
plugins.security.ssl.transport.pemcert_filepath: $conf/certs/indexer.pem
plugins.security.ssl.transport.pemkey_filepath: $conf/certs/indexer-key.pem
plugins.security.ssl.transport.pemtrustedcas_filepath: $conf/certs/root-ca.pem
plugins.security.ssl.http.enabled: true
plugins.security.ssl.transport.enforce_hostname_verification: false
plugins.security.ssl.transport.resolve_hostname: false
plugins.security.authcz.admin_dn:
- "CN=admin,OU=Wazuh,O=Wazuh,L=California,C=US"
plugins.security.nodes_dn:
- "CN=wazuh.indexer,OU=Wazuh,O=Wazuh,L=California,C=US"
plugins.security.restapi.roles_enabled:
- "all_access"
- "security_rest_api_access"
plugins.security.system_indices.enabled: true
plugins.security.allow_default_init_securityindex: true
cluster.routing.allocation.disk.threshold_enabled: false
YML
chown wazuh-indexer:wazuh-indexer "$conf/opensearch.yml"
export JAVA_HOME=/usr/share/wazuh-indexer/jdk
hash="$(bash /usr/share/wazuh-indexer/plugins/opensearch-security/tools/hash.sh -p "$password" 2>/dev/null | tail -n1)"
cat > "$conf/opensearch-security/internal_users.yml" <<EOF
_meta:
  type: "internalusers"
  config_version: 2

admin:
  hash: "$hash"
  reserved: true
  backend_roles:
  - "admin"
  description: "Admin of the e2e run"
EOF
chown wazuh-indexer:wazuh-indexer "$conf/opensearch-security/internal_users.yml"
install -d -o wazuh-indexer -g wazuh-indexer /var/lib/wazuh-indexer /var/log/wazuh-indexer /run/wazuh-indexer
runuser -u wazuh-indexer -- env OPENSEARCH_PATH_CONF="$conf" OPENSEARCH_JAVA_OPTS="-Xms1g -Xmx1g" JAVA_HOME="$JAVA_HOME" \
    /usr/share/wazuh-indexer/bin/opensearch -d -p /run/wazuh-indexer/wazuh-indexer.pid
ready() {
    local what="$1" seconds="$2"
    shift 2
    local end=$((SECONDS + seconds))
    until "$@" >/dev/null 2>&1; do
        if [ "$SECONDS" -ge "$end" ]; then
            echo "$what not ready after ${seconds}s" >&2
            tail -n 40 /var/log/wazuh-indexer/wazuh-cluster.log 2>/dev/null >&2 || true
            return 1
        fi
        sleep 3
    done
    echo "$what ready after $SECONDS s"
}
ready "indexer port" 600 curl -s --cacert "$certs/root-ca.pem" -o /dev/null https://127.0.0.1:9200/
bash /usr/share/wazuh-indexer/plugins/opensearch-security/tools/securityadmin.sh -cd "$conf/opensearch-security/" -nhnv \
    -cacert "$conf/certs/root-ca.pem" -cert "$conf/certs/admin.pem" -key "$conf/certs/admin-key.pem" -h 127.0.0.1 -p 9200 -icl >/dev/null
ready "indexer sign-in" 300 curl -sf --cacert "$certs/root-ca.pem" -u "admin:$password" https://127.0.0.1:9200/_cluster/health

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

# Filebeat ships the manager's alerts.json to the indexer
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
filebeat keystore add password --stdin --force < "$pwfile" >/dev/null
filebeat test output >/dev/null
setsid nohup filebeat >/var/log/filebeat-stdout.log 2>&1 < /dev/null &
ready "the wazuh-alerts template" 300 curl -sf --cacert "$certs/root-ca.pem" -u "admin:$password" https://127.0.0.1:9200/_template/wazuh
echo "filebeat started"
