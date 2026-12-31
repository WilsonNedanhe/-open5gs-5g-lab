#!/bin/sh
# A separate, disposable UE inside an opt-in trial guest. No raw UE log export.
set -eu

# A private FIFO has one writer, the newly launched nr-ue. Advance only through
# one ordered NAS exchange. Authentication retries before security mode are OK.
collect() {
    expect=request
    while IFS= read -r line; do
        [ "$expect" != done ] || continue
        case "$line" in
            *'[nas]'*'Sending Initial Registration'*) step=request; next=challenge ;;
            *'[nas]'*'Authentication Request received'*)
                if [ "$expect" = security ]; then continue; fi
                step=challenge; next=security ;;
            *'[nas]'*'Security Mode Command received'*) step=security; next=registered ;;
            *'[nas]'*'Initial Registration is successful'*) step=registered; next=pdu ;;
            *'[nas]'*'PDU Session establishment is successful PSI[1]'*) step=pdu; next=done ;;
            *'[nas]'*'Authentication Reject received'*) step=auth_reject ;;
            *'[nas]'*'Initial Registration failed ['*) step=registration_failed ;;
            *'[nas]'*'PDU Session Establishment Reject received'*) step=session_reject ;;
            *'[nas]'*'SM forwarding failure for message type'*) step=sm_forwarding ;;
            *) continue ;;
        esac
        if [ "$step" != "$expect" ]; then
            # Never export a raw cause string, subscriber identity or NAS line.
            case "$expect:$step" in
                security:auth_reject|challenge:auth_reject|pdu:session_reject|pdu:sm_forwarding|\
                challenge:registration_failed|security:registration_failed|registered:registration_failed) ;;
                *) step=sequence ;;
            esac
            echo "$step" > /run/access.error
            mv /run/access.error /run/access.invalid
            expect=done
        else
            mark "$step"
            expect=$next
            if [ "$expect" = done ]; then touch /run/access.pdu; fi
        fi
    done
}

[ "$(hostname)" = corescope ] && [ "$ASSURE" = 1 ] && [ "$LAB_TRIAL" -gt 0 ] || exit 1
case "$CHALLENGE:$N4_DRILL:$N6_DRILL" in
    n4:repair:0|n6:0:repair) ;;
    *) exit 1 ;;
esac
[ -s /fresh.yaml ] && [ -x /nr-cli ] || exit 1
umask 077
printf 'corescope_access_id{scope="%s"} %s\n' "$CHALLENGE" "$LAB_TRIAL" > /run/access.rows
mark() {
    printf 'corescope_access_seconds{step="%s"} %s\n' "$1" "$(date +%s)" >> /run/access.rows
}
publish() {
    cp /run/access.rows /run/access.next
    mv /run/access.next /run/access.prom
}
fresh() {
    /sbin/ip netns exec fresh "$@"
}
address() {
    /sbin/ip -n "$1" -4 -o addr show dev uesimtun0 2>/dev/null | awk 'NR==1 {print $4}'
}
client() {
    fresh timeout 5 /ran/ld-linux-x86-64.so.2 --library-path /ran /nr-cli "$@" 2>/dev/null
}
request() {
    expected="$LAB_TRIAL-$1-$(date +%s)"
    echo "$expected" > /run/dn-http/access
    actual=$(/sbin/ip netns exec "$2" timeout 6 wget -q -O - http://192.0.2.2:8089/access) || return 1
    [ "$actual" = "$expected" ] || return 1
    mark "$1"
    publish
}
failed() {
    if [ -f /run/access.invalid ]; then reason=$(cat /run/access.invalid); fi
    stopped=$(date +%s)
    if [ "$reason" = nas_timeout ] && [ -f /run/events/.dnn-warning ]; then
        # Only correlate an AMF warning during the registered UE's PDU wait.
        registered=$(awk '$1 == "corescope_access_seconds{step=\"registered\"}" {print $2}' /run/access.rows)
        warning=$(cat /run/events/.dnn-warning)
        if [ -n "$registered" ] && [ "$registered" -le "$warning" ] && [ "$warning" -le "$stopped" ]; then
            reason=dnn_slice
        fi
    fi
    printf 'corescope_access_seconds{step="failed",reason="%s"} %s\n' "$reason" "$stopped" >> /run/access.rows
    publish
    echo "LAB: fresh UE service check incomplete"
    if [ -n "${pid:-}" ]; then kill "$pid" 2>/dev/null || true; fi
}
publish
until [ -f /run/access.start ]; do sleep 1; done
reason=setup
trap failed EXIT
grep -q "stage=\"committed\",scope=\"$CHALLENGE\"" /run/repair.prom
grep -q '^corescope_challenge_second_seconds [1-9]' /run/challenge.prom
original=$(address ue)
[ -n "$original" ]
mark started
publish

# The radio link reaches only the existing gNB's simulator address. There is
# no default route, shared UE tunnel or route to the private application yet.
/sbin/ip netns add fresh
/sbin/ip link add fresh-radio type veth peer name fresh-gnb netns gnb
/sbin/ip link set fresh-radio netns fresh
/sbin/ip -n gnb addr add 198.18.0.17/30 dev fresh-gnb
/sbin/ip -n gnb link set fresh-gnb up
/sbin/ip -n fresh link set lo up
/sbin/ip -n fresh addr add 198.18.0.18/30 dev fresh-radio
/sbin/ip -n fresh link set fresh-radio up
/sbin/ip -n fresh route add 198.18.0.1/32 via 198.18.0.17
mkfifo /run/access.fifo
collect < /run/access.fifo &
/sbin/ip netns exec fresh /ran/ld-linux-x86-64.so.2 --library-path /ran /ran/nr-ue -c /fresh.yaml -r > /run/access.fifo 2>&1 &
pid=$!
reason=nas_timeout
for i in $(seq 1 45); do
    sleep 1
    publish
    [ ! -f /run/access.invalid ]
    if [ -f /run/access.pdu ] && [ -n "$(address fresh)" ]; then break; fi
done
[ -f /run/access.pdu ]
reason=tunnel
new=$(address fresh)
[ -n "$new" ]
[ "$new" != "$original" ]
/sbin/ip -n fresh route add 192.0.2.2/32 dev uesimtun0
mark tunnel
publish
sleep 2
reason=http
request first fresh
sleep 6
request second fresh
reason=release
# Give the controller time to observe the two active UEs in separate scrapes.
sleep 15
node=$(client --dump | awk 'NF {count++; name=$0} END {if(count==1) print name}')
[ -n "$node" ]
client "$node" -e 'deregister switch-off' >/dev/null
mark release
publish
for i in $(seq 1 24); do
    sleep 1
    if [ -z "$(address fresh)" ]; then break; fi
done
[ -z "$(address fresh)" ]
reason=original
[ "$(address ue)" = "$original" ]
request restored ue
trap - EXIT
echo "LAB: fresh UE released and original HTTP service verified"
