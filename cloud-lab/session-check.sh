#!/bin/sh
# Optional exercise in the disposable single-UE guest, after a committed repair.
set -eu
[ "$VALIDATE_PDU" = 1 ] && [ "$N4_DRILL" = repair ] && [ "$(hostname)" = corescope ] || exit 1
grep -q 'stage="committed",scope="n4"' /run/repair.prom

ue() {
    /sbin/ip netns exec ue "$@"
}
client() {
    ue timeout 5 /ran/ld-linux-x86-64.so.2 --library-path /ran /nr-cli "$@"
}
cli() {
    if output=$(client "$node" -e "$1" 2>&1); then
        return 0
    fi
    case "$output" in
        *"No node found"*) echo "LAB: UE client could not locate node" ;;
        *"not found"*|*"No such file"*) echo "LAB: UE client unavailable" ;;
        *"Invalid"*|*"Unknown"*) echo "LAB: UE client rejected command" ;;
        *) echo "LAB: UE client error" ;;
    esac
    return 1
}
tunnel() {
    /sbin/ip -n ue -4 addr show dev "$1" 2>/dev/null | grep -q 'inet '
}
reply() {
    ue ping -I "$1" -c 1 -W 2 192.0.2.2 >/dev/null 2>&1
}

sleep 2
echo "LAB: requesting a second PDU session"
# Only the UE has its command interface enabled. Keep its name in the guest.
node=$(client --dump 2>/dev/null | awk 'NF {count++; name=$0} END {if(count==1) print name}')
[ -n "$node" ] || { echo "LAB: expected one UERANSIM node"; exit 1; }
tunnel uesimtun0 && ! tunnel uesimtun1 || { echo "LAB: unexpected tunnel baseline"; exit 1; }
[ -f /run/events/upf_session ] && [ ! -f /run/events/second_pdu ] || exit 1
reply uesimtun0 || { echo "LAB: original echo unavailable"; exit 1; }
echo "LAB: single-session baseline confirmed"
# A clean boot has exactly PSI 1. Only release PSI 2 from this one request.
# Keep listening for a late accept after a test failure. UERANSIM can
# retransmit when radio access is delayed under software emulation.
cleanup() {
    for i in $(seq 1 55); do
        if [ -f /run/events/second_pdu ]; then
            cli 'ps-release 2' || true
            return
        fi
        sleep 1
    done
}
cli 'ps-establish IPv4 --sst 1 --dnn internet'
trap 'cleanup &' EXIT
for i in $(seq 1 42); do
    [ -f /run/events/second_pdu ] && [ -f /run/events/second_upf ] && tunnel uesimtun1 && break
    sleep 1
done
[ -f /run/events/second_pdu ] && [ -f /run/events/second_upf ] && tunnel uesimtun1 || exit 1
echo "LAB: second PDU tunnel active"
reply uesimtun1
sleep 2
reply uesimtun1
echo "LAB: second PDU echo verified"
# Leave time for a Prometheus scrape of the temporary second session.
sleep 12
cli 'ps-release 2'
trap - EXIT
for i in $(seq 1 36); do
    if ! tunnel uesimtun1; then break; fi
    sleep 1
done
if tunnel uesimtun1; then exit 1; fi
tunnel uesimtun0
reply uesimtun0
echo "LAB: second PDU released and original echo verified"
