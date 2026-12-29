#!/usr/bin/env bash
# Set up the ScreenTime MQTT broker on the internet-facing host.
#
#   broker-setup.sh init  --host broker.example.org      # CA, broker cert, config, unit
#   broker-setup.sh client ada-laptop                 # one certificate per device
#   broker-setup.sh check                                # verify what was written
#
# Everything lands under --dir (default /etc/mosquitto/screentime).  The unit
# file and the service directory are only touched with --install, so the whole
# thing can be rehearsed in a scratch directory first.
set -euo pipefail

DIR=/etc/mosquitto/screentime
STATE=/var/lib/mosquitto-screentime
TOPIC_ROOT=screentime
PROTOCOL=1
HOST=
CHILD=
DEVICE=
DAYS=3650
INSTALL=no
PORT=8883

die() { printf 'broker-setup: %s\n' "$*" >&2; exit 1; }
say() { printf '  %s\n' "$*"; }

need_root() { [ "$(id -u)" = 0 ] || [ "$INSTALL" = no ] || die "run as root, or without --install"; }

# ---------------------------------------------------------------- init

cmd_init() {
    [ -n "$HOST" ] || die "init needs --host (the DNS name clients dial)"
    need_root
    install -d -m 755 "$DIR"
    install -d -m 700 "$DIR/private"

    if [ -f "$DIR/ca.crt" ]; then
        say "CA exists, keeping it ($DIR/ca.crt)"
    else
        say "creating CA"
        openssl req -x509 -newkey rsa:4096 -sha256 -days "$DAYS" -nodes \
            -keyout "$DIR/private/ca.key" -out "$DIR/ca.crt" \
            -subj "/CN=ScreenTime CA/O=screentime" \
            -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
            -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
        chmod 600 "$DIR/private/ca.key"
    fi

    # The broker certificate carries the name clients dial.  Without a SAN a
    # modern client refuses it no matter how correct the CN is.
    say "creating broker certificate for $HOST"
    _issue broker "$HOST" serverAuth
    install -m 644 "$DIR/private/broker.crt" "$DIR/broker.crt"
    # The broker runs as user "mosquitto" and reads these after dropping
    # privileges, so group read is required.  600 root-only is the failure
    # that shows up as "status=13" (EACCES) and nothing else in the log.
    install -m 640 "$DIR/private/broker.key" "$DIR/broker.key"

    write_conf
    write_acl
    [ "$INSTALL" = yes ] && do_install
    cmd_check
}

# Generic issue: $1 = CN, $2 = SAN or empty, $3 = extended key usage
_issue() {
    local cn=$1 san=${2:-} eku=${3:-clientAuth}
    local ext="$DIR/private/$cn.ext"
    {
        echo "basicConstraints=critical,CA:FALSE"
        echo "keyUsage=critical,digitalSignature,keyEncipherment"
        echo "extendedKeyUsage=$eku"
        echo "subjectKeyIdentifier=hash"
        echo "authorityKeyIdentifier=keyid,issuer"
        [ -n "$san" ] && echo "subjectAltName=DNS:$san"
    } >"$ext"

    openssl req -newkey rsa:2048 -sha256 -nodes \
        -keyout "$DIR/private/$cn.key" -out "$DIR/private/$cn.csr" \
        -subj "/CN=$cn/O=screentime" 2>/dev/null
    openssl x509 -req -in "$DIR/private/$cn.csr" -sha256 -days "$DAYS" \
        -CA "$DIR/ca.crt" -CAkey "$DIR/private/ca.key" -CAcreateserial \
        -extfile "$ext" -out "$DIR/private/$cn.crt" 2>/dev/null
    rm -f "$DIR/private/$cn.csr" "$ext"
}

cmd_client() {
    local id=${1:-}
    [ -n "$id" ] || die "client needs an identity, e.g. ada-laptop"
    [ -f "$DIR/ca.crt" ] || die "no CA in $DIR; run init first"
    need_root
    # The CN becomes the MQTT username (use_identity_as_username), and the ACL
    # names certificates by it.  A CN with a slash or space cannot be a topic.
    case "$id" in *[!A-Za-z0-9._-]*) die "identity may only contain A-Za-z0-9._-";; esac
    # "server" and "homeassistant" are not devices: their rights come from the
    # fixed blocks at the top of the ACL, and they are named in it already.
    local principal=no
    case "$id" in server|homeassistant) principal=yes;;
        zeitfarm-web-authority|zf-pair-*) die "reserved managed service identity";;
    esac
    if [ "$principal" = no ]; then
        [ -n "$CHILD" ] || die "client needs --child (whose time this device spends)"
        [ -n "$DEVICE" ] || die "client needs --device (the name in the topic, e.g. laptop)"
    fi
    case "$CHILD$DEVICE" in *[!A-Za-z0-9._-]*) die "child and device may only contain A-Za-z0-9._-";; esac
    [ ! -e "$DIR/private/$id.crt.revoked" ] || die "revoked identity; choose a fresh CN"
    [ -f "$DIR/private/$id.crt" ] && die "$id already has a certificate; delete $DIR/private/$id.* to reissue"
    say "issuing certificate for $id"
    _issue "$id" "" clientAuth
    install -m 644 "$DIR/private/$id.crt" "$DIR/$id.crt"
    install -m 600 "$DIR/private/$id.key" "$DIR/$id.key"
    # The ledger topic is screentime/v1/<child>/<device>/..., two levels, and a
    # mosquitto pattern only substitutes one %u into one topic level.  So the
    # grant is spelled out per device instead of wildcarded: one block per
    # certificate, each naming exactly the topics that certificate may touch.
    if [ "$principal" = no ]; then
      touch "$DIR/devices"
      grep -q "^$CHILD $DEVICE " "$DIR/devices" && die "$CHILD/$DEVICE already has a client certificate"
      printf '%s %s %s\n' "$CHILD" "$DEVICE" "$id" >>"$DIR/devices"
      write_acl
      reload_if_running
    fi
    if [ "$principal" = no ]; then
        # Show what this certificate is pinned to.  --child and --device are not
        # labels: they are the topic path the server reads the account by, and
        # reissuing under a different name is the only way to change them.
        say "this certificate may only use:"
        say "  $TOPIC_ROOT/v$PROTOCOL/$CHILD/$DEVICE/up"
        say "  $TOPIC_ROOT/v$PROTOCOL/$CHILD/$DEVICE/down"
    fi
    say "copy $DIR/$id.crt and $DIR/$id.key to the device, plus $DIR/ca.crt"
}

cmd_revoke() {
    local id=${1:-}
    [ -n "$id" ] || die "revoke needs an identity"
    need_root
    case "$id" in
        server|homeassistant|broker|ca|zeitfarm-web-authority|zf-pair-*|*[!A-Za-z0-9._-]*)
            die "revoke requires a manual device identity";;
    esac
    rm -f "$DIR/private/$id.key" "$DIR/$id.key"
    if [ -f "$DIR/private/$id.crt" ]; then
        mv "$DIR/private/$id.crt" "$DIR/private/$id.crt.revoked"
        rm -f "$DIR/$id.crt"
    fi
    if [ -f "$DIR/devices" ]; then
        local tmp
        tmp=$(mktemp "$DIR/.devices.XXXXXX")
        awk -v id="$id" '$3 != id' "$DIR/devices" > "$tmp"
        mv "$tmp" "$DIR/devices"
        write_acl
        reload_if_running
    fi
    say "certificate of $id taken out of the ACL and its key deleted"
    say "the certificate still verifies; keep its CN out of the ACL and verify the broker reload"
}

write_conf() {
    cat >"$DIR/screentime.conf" <<CONF
# ScreenTime broker.  Separate from the house broker on purpose: this one is
# reachable from the internet, and its ACL is the only thing that decides who
# may speak for which child.
per_listener_settings true
# Global broker ceiling, including history replies and managed pairing.
# The device decoder independently enforces 16 KiB.
message_size_limit 1048576

listener $PORT
allow_anonymous false
cafile   $DIR/ca.crt
certfile $DIR/broker.crt
keyfile  $DIR/broker.key
require_certificate true
use_identity_as_username true
tls_version tlsv1.2

acl_file $DIR/acl

persistence true
persistence_location $STATE/
log_dest syslog
log_type error
log_type warning
log_type notice
connection_messages true
CONF
    say "wrote $DIR/screentime.conf (port $PORT, mTLS only)"
}

write_acl() {
    local tmp
    tmp=$(mktemp "$DIR/.acl.XXXXXX")
    {
        cat <<'ACL'
# The house server reads every device and answers it.  Its certificate has CN
# "server", which becomes its username.
user server
topic read  screentime/v1/+/+/up
topic write screentime/v1/+/+/down
topic write screentime/v1/+/state
topic read  screentime/v1/+/cmd
topic write screentime/v1/+/ack
topic read  screentime/web/v1/request/+
topic write screentime/web/v1/reply/+

# Home Assistant commands and observes, nothing else.
user homeassistant
topic write screentime/v1/+/cmd
topic read  screentime/v1/+/ack
topic read  screentime/v1/+/state

# Dedicated web authority; no device certificate has this identity.
user zeitfarm-web-authority
topic write screentime/web/v1/request/+
topic read screentime/web/v1/reply/+
ACL
        # One block per device certificate.  A device speaks only for itself:
        # its own /up and /down, never a sibling's, never /cmd.
        if [ -s "$DIR/devices" ]; then
            printf '\n# Devices\n'
            while read -r child device cn; do
                [ -n "$cn" ] || continue
                printf '\nuser %s\ntopic write screentime/v1/%s/%s/up\ntopic read  screentime/v1/%s/%s/down\n' \
                    "$cn" "$child" "$device" "$child" "$device"
            done <"$DIR/devices"
        fi
        /usr/bin/python3 -m screentime.pair_signer --acl-fragment "$DIR"
    } >"$tmp"
    if [ -e "$DIR/acl" ]; then
        chown --reference="$DIR/acl" "$tmp"
    fi
    chmod 640 "$tmp"
    mv -f "$tmp" "$DIR/acl"
    # Not world-readable, but the broker user must still be able to read it:
    # 640 root:mosquitto, the same rule as the key file.
    chmod 640 "$DIR/acl"
    say "wrote $DIR/acl"
}

reload_if_running() {
    systemctl is-active --quiet screentime-broker 2>/dev/null && {
        systemctl reload screentime-broker && say "reloaded the broker"
    } || true
}

do_install() {
    install -d -o mosquitto -g mosquitto -m 750 "$STATE"
    cat >/etc/systemd/system/screentime-broker.service <<UNIT
[Unit]
Description=ScreenTime MQTT broker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=mosquitto
Group=mosquitto
ExecStart=/usr/sbin/mosquitto -c $DIR/screentime.conf
ExecReload=/bin/kill -HUP \$MAINPID
Restart=on-failure
ReadWritePaths=$STATE

[Install]
WantedBy=multi-user.target
UNIT
    chown -R root:mosquitto "$DIR"
    chmod 750 "$DIR"
    # Belt and braces: exactly what the broker user must read.
    chmod 640 "$DIR/broker.key" "$DIR/acl" 2>/dev/null || true
    systemctl daemon-reload
    say "installed /etc/systemd/system/screentime-broker.service"

    # The server on this host is a client of its own broker, and this listener
    # demands a certificate from every connection -- so "no certificate needed
    # on localhost" was wrong.  Issuing it here removes a copy step that used
    # to leave a server that could not start: FileNotFoundError on ca.crt, and
    # nothing in the message saying which file it wanted where.
    local name
    name=$(openssl x509 -in "$DIR/broker.crt" -noout -ext subjectAltName 2>/dev/null \
        | sed -n 's/.*DNS:\([^,[:space:]]*\).*/\1/p' | head -1)
    [ -n "$name" ] || name=$(hostname -f 2>/dev/null || hostname)
    if [ ! -f /etc/screentime/server.crt ]; then
        say "issuing certificate for server"
        _issue server "" clientAuth
        install -d -m 755 /etc/screentime
        install -m 644 "$DIR/private/server.crt" /etc/screentime/server.crt
        install -m 600 "$DIR/private/server.key" /etc/screentime/server.key
        install -m 644 "$DIR/ca.crt" /etc/screentime/ca.crt
    fi
    if [ ! -f /etc/screentime/server.toml ]; then
        cat >/etc/screentime/server.toml <<TOML
# Written by screentime-broker-setup init --install.  The server talks to the broker
# on this host, which is why host = $name and not localhost: the broker
# certificate names $name, and a client verifies that name.
[screentime]
database = "/var/lib/screentime/ledger.db"
chunk_seconds = 900

[broker]
host = "$name"
port = $PORT
ca_file = "/etc/screentime/ca.crt"
cert_file = "/etc/screentime/server.crt"
key_file = "/etc/screentime/server.key"
TOML
        chmod 644 /etc/screentime/server.toml
        say "wrote /etc/screentime/server.toml (broker $name:$PORT)"
    fi
    say "next: systemctl enable --now screentime-broker"
    say "then: systemctl enable --now screentime-server"
}

# ---------------------------------------------------------------- check

cmd_check() {
    local bad=0
    for f in ca.crt broker.crt broker.key screentime.conf acl; do
        if [ -f "$DIR/$f" ]; then say "ok    $f"; else say "MISSING  $f"; bad=1; fi
    done
    [ -f "$DIR/private/ca.key" ] && say "ok    private/ca.key" || { say "MISSING  private/ca.key"; bad=1; }

    # The check runs as root, the service does not.  Anything root can read,
    # mosquitto may still not -- so test as the service user, or this check
    # certifies a broker that cannot start.
    if id mosquitto >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
        for f in broker.crt broker.key ca.crt acl; do
            if [ -f "$DIR/$f" ] && runuser -u mosquitto -- test -r "$DIR/$f" 2>/dev/null; then
                say "ok    mosquitto can read $f"
            else
                say "DENIED  mosquitto cannot read $f -- the broker will not start"; bad=1
            fi
        done
        if runuser -u mosquitto -- test -w "$STATE" 2>/dev/null; then
            say "ok    mosquitto can write $STATE"
        else
            say "DENIED  mosquitto cannot write $STATE"; bad=1
        fi
    fi

    # The server runs as an unprivileged user and reads its key through
    # systemd's LoadCredential; without those lines in the unit it dies on
    # "Permission denied", which reads like a network fault and costs an
    # evening.  A stale unit from an older package is the usual cause.
    if [ -f /etc/screentime/server.key ]; then
        if grep -q '^LoadCredential=server.key:' \
             /usr/lib/systemd/system/screentime-server.service 2>/dev/null; then
            say "ok    server key is handed to the service by the unit"
        else
            say "STALE   screentime-server.service has no LoadCredential= for server.key;"
            say "        the server runs as an unprivileged user and cannot read it."
            say "        Install a package from 0.4.2 on, or add the three lines by hand."
            bad=1
        fi
    fi

    if [ -f "$DIR/broker.crt" ]; then
        local exp
        exp=$(openssl x509 -in "$DIR/broker.crt" -noout -enddate | cut -d= -f2)
        say "broker certificate valid until $exp"
        openssl x509 -in "$DIR/broker.crt" -noout -ext subjectAltName 2>/dev/null | tail -1 | sed 's/^ */      /'
        # A key that does not match its certificate is the classic silent failure.
        if [ "$(openssl x509 -in "$DIR/broker.crt" -noout -modulus | openssl sha256)" = \
             "$(openssl rsa -in "$DIR/broker.key" -noout -modulus 2>/dev/null | openssl sha256)" ]; then
            say "broker key matches certificate"
        else
            say "BROKEN   broker key does not match certificate"; bad=1
        fi
    fi

    if [ -s "$DIR/devices" ]; then
        while read -r child device cn; do
            if grep -q "^user $cn$" "$DIR/acl" 2>/dev/null; then
                say "ok    acl entry for $cn -> $child/$device"
            else
                say "MISSING  acl entry for $cn"; bad=1
            fi
        done <"$DIR/devices"
    fi

    if systemctl is-active --quiet screentime-broker 2>/dev/null; then
        say "broker already running; skipped temporary listener check"
    elif command -v mosquitto >/dev/null; then
        # Run in foreground with a deadline; never pkill a production broker.
        local status=0
        timeout 2s mosquitto -c "$DIR/screentime.conf" -v >/tmp/st-broker-check.log 2>&1 || status=$?
        if [ "$status" = 124 ]; then
            say "mosquitto accepted the configuration"
        else
            say "BROKEN   mosquitto exited during the configuration test:"
            tail -3 /tmp/st-broker-check.log | sed 's/^/      /'
            bad=1
        fi
    else
        say "mosquitto not installed here (apt install mosquitto)"
    fi
    return $bad
}

# ---------------------------------------------------------------- args

usage() {
    cat <<'EOF'
broker-setup.sh init   --host <dns-name> [--install]
    Create the CA, the broker certificate and the mosquitto configuration.
    <dns-name> is the name clients dial (bramble.poeml.de).

broker-setup.sh client <id> [--child <account> --device <name>]
    Issue one certificate.  Three different names are involved:

    <id>        certificate name and MQTT username.  Free choice, only has to
                be unique and use A-Za-z0-9._- .  Never appears in the ledger.
    --child     the account the time is booked on.  Goes literally into the
                topic screentime/v1/<child>/<device>/... -- it must match the
                account name the server and the parents use.
    --device    which device of that child this is; appears in the parents'
                view (laptop, desktop, tablet).

    The fixed identities "server" and "homeassistant" take no --child/--device:
    their rights come from fixed blocks in the ACL.  Those two names are not
    free.

broker-setup.sh revoke <id>     Remove a certificate and its ACL block.
broker-setup.sh check           Verify what was written, as the broker user.
EOF
}

[ $# -gt 0 ] || { usage; exit 2; }
case "$1" in -h|--help|help) usage; exit 0;; esac
CMD=$1; shift
while [ $# -gt 0 ]; do
    case "$1" in
        --host) HOST=$2; shift 2;;
        --dir) DIR=$2; shift 2;;
        --port) PORT=$2; shift 2;;
        --days) DAYS=$2; shift 2;;
        --child) CHILD=$2; shift 2;;
        --device) DEVICE=$2; shift 2;;
        --install) INSTALL=yes; shift;;
        -*) die "unknown option $1";;
        *) ID=$1; shift;;
    esac
done
# "install" is the word everyone reaches for, and it was in the docs; say what
# to type instead of only that it is unknown.
if [ "$CMD" = install ]; then
    die "there is no 'install' command.  To install the service and the server's own identity:
    screentime-broker-setup init --host <dns-name> --install"
fi

if [ "$CMD" = init ]; then
    install -d -m 755 "$DIR"
fi
# Same lock as the local signer, including during CA/ACL initialization.
if [ -d "$DIR" ]; then
    exec 9>>"$DIR/.pairing.lock"
    flock -x 9
fi

case "$CMD" in
    init) cmd_init;;
    client) cmd_client "${ID:-}";;
    revoke) cmd_revoke "${ID:-}";;
    check) cmd_check;;
    *) die "unknown command $CMD";;
esac
