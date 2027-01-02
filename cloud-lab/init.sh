#!/bin/sh
# PID 1 inside the disposable guest only.
set -eu
export PATH=/opt/open5gs/bin:/bin
/bin/busybox mkdir -p /sbin
/bin/busybox mv /bin/ip /sbin/ip
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mkdir -p /dev/shm /dev/pts /run/netns /etc/netns /probe
mount -t tmpfs tmpfs /dev/shm
mount -t devpts devpts /dev/pts
hostname corescope
while read -r module; do
    insmod "/modules/$module"
done < /modules/order
echo "LAB: guest network modules loaded"

/sbin/ip link set lo up
/sbin/ip link set eth0 up
/sbin/ip addr add 10.0.2.15/24 dev eth0
# Reply to Prometheus through QEMU user networking. The outer container
# belongs only to the private Compose network.
/sbin/ip route add default via 10.0.2.2
/sbin/ip tuntap add name ogstun mode tun
/sbin/ip addr add 10.45.0.1/16 dev ogstun
/sbin/ip link set ogstun up
echo 1 > /proc/sys/net/ipv4/ip_forward

# Separate namespaces ensure the kernel cannot deliver UE test traffic locally.
peer() {
    /sbin/ip netns add "$1"
    /sbin/ip link add "$1-host" type veth peer name "$1-peer"
    /sbin/ip link set "$1-peer" netns "$1"
    /sbin/ip addr add "$2.1/30" dev "$1-host"
    /sbin/ip link set "$1-host" up
    /sbin/ip -n "$1" link set lo up
    /sbin/ip -n "$1" addr add "$2.2/30" dev "$1-peer"
    /sbin/ip -n "$1" link set "$1-peer" up
}
peer ue 198.18.0
peer dn 192.0.2
/sbin/ip -n dn route add 10.45.0.0/16 via 192.0.2.1

# Separate N2 (SCTP) from N3 (GTP-U). Keep radio simulation inside the RAN.
# Static neighbors and no IPv6 on N3 keep discovery out of the link counters.
/sbin/ip netns add gnb
/sbin/ip -n gnb link set lo up
/sbin/ip link set ue-host netns gnb
/sbin/ip -n gnb addr add 198.18.0.1/30 dev ue-host
/sbin/ip -n gnb link set ue-host up
for link in n2 n3; do
    /sbin/ip link add "$link" type veth peer name "$link-gnb" netns gnb
    if [ "$link" = n3 ]; then
        echo 1 > /proc/sys/net/ipv6/conf/n3/disable_ipv6
        /sbin/ip netns exec gnb sh -c 'echo 1 > /proc/sys/net/ipv6/conf/n3-gnb/disable_ipv6'
    fi
    /sbin/ip link set "$link" up
    /sbin/ip -n gnb link set "$link-gnb" up
done
/sbin/ip addr add 198.18.0.5/30 dev n2
/sbin/ip -n gnb addr add 198.18.0.6/30 dev n2-gnb
/sbin/ip addr add 198.18.0.9/30 dev n3
/sbin/ip -n gnb addr add 198.18.0.10/30 dev n3-gnb
peer_mac=$(/sbin/ip netns exec gnb cat /sys/class/net/n3-gnb/address)
/sbin/ip neigh replace 198.18.0.10 lladdr "$peer_mac" nud permanent dev n3
/sbin/ip -n gnb neigh replace 198.18.0.9 lladdr "$(cat /sys/class/net/n3/address)" nud permanent dev n3-gnb

# Start collecting before registration so rejected attempts are visible even
# if the UE never gets a tunnel. The FIFO reader retains the original console.
mkdir -p /run/events
mkfifo /run/lab-log
sh /events.sh /run/events /run/quality.prom < /run/lab-log &
exec > /run/lab-log 2>&1
httpd -p 10.0.2.15:9095 -h /probe
publish() {
    printf 'corescope_events_published_seconds %s\n' "$(date +%s)" > /probe/tmp
    for file in /run/events/*; do
        [ -f "$file" ] || continue
        printf 'corescope_event_time_seconds{event="%s"} %s\n' "${file##*/}" "$(cat "$file")" >> /probe/tmp
    done
    if [ -f /run/quality.prom ]; then
        cat /run/quality.prom >> /probe/tmp
    fi
    if [ -f /run/measurement ]; then
        cat /run/measurement >> /probe/tmp
    fi
    if [ -f /run/repair.prom ]; then
        cat /run/repair.prom >> /probe/tmp
    fi
    if [ -f /run/challenge.prom ]; then
        cat /run/challenge.prom >> /probe/tmp
    fi
    if [ "${REHEARSAL:-0}" = dnn ] && [ -f /run/events/.dnn-warning ]; then
        printf 'corescope_rehearsal_warning_seconds{trial="%s"} %s\n' "$LAB_TRIAL" "$(cat /run/events/.dnn-warning)" >> /probe/tmp
    fi
    if [ -f /run/access.prom ]; then
        cat /run/access.prom >> /probe/tmp
    fi
    mv /probe/tmp /probe/metrics
}

cd /opt/open5gs
if [ "$N4_DRILL" = repair ]; then
    . /n4.sh
    prepare_n4
fi
sed -i '/^  ngap:/,/address:/s/127.0.0.5/198.18.0.5/' etc/open5gs/amf.yaml
sed -i '/^  gtpu:/,/address:/s/127.0.0.7/198.18.0.9/' etc/open5gs/upf.yaml
export LD_LIBRARY_PATH=/opt/open5gs/lib/x86_64-linux-gnu
sed -i "s|mongodb://localhost/|mongodb://$DB_ADDR/|" etc/open5gs/udr.yaml etc/open5gs/pcf.yaml
# Size Open5GS pools for this single-UE guest.
sed -i '/^  max:$/d; s/^global:$/global: {max: {ue: 16, peer: 32}}/' etc/open5gs/*.yaml
mkdir -p var/log/open5gs
for nf in nrf scp ausf udm udr pcf bsf nssf upf smf amf; do
    "open5gs-${nf}d" -c "etc/open5gs/$nf.yaml" &
    case "$nf" in nrf|scp) sleep 2 ;; esac
done
unset LD_LIBRARY_PATH

# Wait for the AMF's SCTP listener before attempting NG Setup.
tries=0
until grep -qw 38412 /proc/net/sctp/eps; do
    tries=$((tries + 1))
    if [ "$tries" -gt 60 ]; then
        echo "LAB: AMF did not open NGAP port 38412"
        exit 1
    fi
    sleep 1
done
echo "LAB: starting simulated base station"
cd /ran
/sbin/ip netns exec gnb /ran/ld-linux-x86-64.so.2 --library-path /ran /ran/nr-gnb -c /gnb.yaml -l &
sleep 5
echo "LAB: starting simulated UE"
# Only the opt-in validation guest needs the simulator's local command
# interface. It remains inside the UE network namespace.
set -- -r
if [ "$VALIDATE_PDU" != 1 ]; then set -- -l "$@"; fi
/sbin/ip netns exec ue /ran/ld-linux-x86-64.so.2 --library-path /ran /ran/nr-ue -c /ue.yaml "$@" &

# Before the first tunnel exists no probe can run. Leave the observation
# unknown until the UE has an IPv4 address. Later tunnel losses are failures.
until /sbin/ip -n ue -4 addr show dev uesimtun0 2>/dev/null | grep -q 'inet '; do
    publish
    sleep 2
done
# The only data destination is the isolated N6 peer. No UE default route exists.
if [ "$CHALLENGE" != 0 ]; then
    sh /trial-probe.sh &
    if [ "$ASSURE" = 1 ]; then sh /assurance.sh & fi
fi
previous=unknown
passes=0
while true; do
    result=0
    started=$(date +%s)
    if /sbin/ip netns exec ue ping -I uesimtun0 -c 1 -W 2 192.0.2.2 >/dev/null 2>&1; then
        result=1
    fi
    if [ "$result" != "$previous" ]; then
        echo "LAB: UE to N6 echo success=$result"
        previous=$result
    fi
    printf '# TYPE corescope_ue_n6_success gauge\ncorescope_ue_n6_success %s\n' "$result" > /run/current
    printf 'corescope_ue_n6_checked_seconds %s\n' "$(date +%s)" >> /run/current
    printf 'corescope_ue_n6_started_seconds %s\n' "$started" >> /run/current
    for direction in rx tx; do
        metric="corescope_n3_${direction}_packets_total"
        packets=$(cat "/sys/class/net/n3/statistics/${direction}_packets")
        printf '# TYPE %s counter\n%s %s\n' "$metric" "$metric" "$packets" >> /run/current
    done
    mv /run/current /run/measurement
    publish
    # At most one private N4 or N6 exercise per boot.
    if [ "$result" = 1 ]; then
        passes=$((passes + 1))
        if [ "$passes" = "${N4_PROBES:-12}" ] && [ "$N4_DRILL" = repair ]; then
            sh /repair.sh "$LAB_TRIAL" n4 &
        elif [ "$passes" = 12 ] && [ "$N6_DRILL" = repair ] && [ "${REHEARSAL:-0}" = 0 ]; then
            /sbin/ip netns exec dn sh /repair.sh "$LAB_TRIAL" n6 &
        elif [ "$passes" = 12 ] && [ "$N6_DRILL" = 1 ]; then
            echo "LAB: suspending private N6 echo replies for 25 seconds"
            /sbin/ip netns exec dn sh -c '
                echo 1 > /proc/sys/net/ipv4/icmp_echo_ignore_all || exit 1
                echo "LAB: private N6 echo replies disabled"
                sleep 25
                echo 0 > /proc/sys/net/ipv4/icmp_echo_ignore_all || exit 1
                echo "LAB: private N6 echo replies enabled"
            ' &
        fi
    fi
    sleep 2
done
