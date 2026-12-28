#!/bin/sh
# One exercise per disposable guest. The boot mode fixes the only permitted action.
set -eu
trial=$1
scope=$2
[ "$trial" = "$LAB_TRIAL" ] && [ "$trial" -gt 0 ] || exit 1
case "$scope:$N6_DRILL:$N4_DRILL" in
    n6:repair:0)
        [ -d /sys/class/net/dn-peer ] || exit 1
        setting=/proc/sys/net/ipv4/icmp_echo_ignore_all
        [ "$(cat "$setting")" = 0 ] || exit 1
        ;;
    n4:0:repair)
        . /n4.sh
        [ -d /sys/class/net/n4-lab ] && [ -f /run/events/pfcp_up ] &&
            [ -f /run/events/upf_pfcp_up ] || exit 1
        ;;
    *) exit 1 ;;
esac
exec 3<>/dev/ttyS1
stty -echo <&3

# Use the guest's monotonic uptime for both deadlines. Controller time and
# wall-clock corrections cannot extend the lease or the fault injection.
tick() {
    read -r uptime rest < /proc/uptime
    now=${uptime%.*}
}
record() {
    stage=$1
    changed=$(date +%s)
    printf 'corescope_repair_id %s\ncorescope_repair_stage_seconds{stage="%s",scope="%s",validate="%s"} %s\n' \
        "$trial" "$stage" "$scope" "$VALIDATE_PDU" "$changed" > /run/repair.next
    mv /run/repair.next /run/repair.prom
    echo "LAB: $scope trial $trial $stage"
}
change() {
    if [ "$scope" = n4 ]; then
        change_n4 "$1"
        return
    fi
    echo "$1" > "$setting"
    [ "$(cat "$setting")" = "$1" ]
    if [ "$1" = 0 ]; then
        echo "LAB: private N6 echo replies enabled"
    else
        echo "LAB: private N6 echo replies disabled"
    fi
}

can_apply() {
    if [ "$scope" = n4 ]; then
        isolated_n4 && both_reported down
    else
        [ "$(cat "$setting")" = 1 ] && grep -qx 'corescope_ue_n6_success 0' /run/measurement
    fi
}
can_commit() {
    if [ "$scope" = n4 ]; then
        both_reported up "$checked"
    else
        [ "$(cat "$setting")" = 0 ]
    fi
}
cleanup() {
    if [ "$scope" = n4 ]; then restore_n4; else echo 0 > "$setting"; fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
tick
start=$now
change 1
record pending
while true; do
    command=
    IFS= read -r -t 1 command <&3 || command=
    tick
    if [ -n "$command" ]; then
        case "$command" in
            "apply $trial"|"reject $trial"|"commit $trial"|"rollback $trial")
                echo "LAB: received $scope ${command%% *} during $stage" ;;
            *) echo "LAB: ignored mismatched $scope command" ;;
        esac
    fi
    if [ "$now" -ge $((start + 105)) ]; then
        change 0
        break
    fi
    case "$stage" in
        pending)
            if [ "$now" -ge $((start + 60)) ]; then
                record expired
            elif [ "$command" = "reject $trial" ]; then
                record rejected
            elif [ "$command" = "apply $trial" ] && can_apply; then
                change 0
                record verifying
                deadline=$((now + 35))
                last=$changed
                passes=0
            fi
            ;;
        verifying)
            # For N4, start counting only after both daemons reassociate.
            # Read both values from the same atomic measurement file.
            set -- $(awk '$1=="corescope_ue_n6_started_seconds" {start=$2}
                          $1=="corescope_ue_n6_success" {ok=$2} END {print start,ok}' /run/measurement)
            checked=$1
            success=$2
            if ! can_commit; then
                passes=0
            elif [ "$checked" -gt "$last" ]; then
                last=$checked
                if [ "$success" = 1 ]; then
                    passes=$((passes + 1))
                else
                    passes=0
                fi
                echo "LAB: guest $scope verification $passes at $checked"
            fi
            if [ "$now" -ge "$deadline" ] || [ "$command" = "rollback $trial" ]; then
                change 1
                record rolled_back
            elif [ "$command" = "commit $trial" ] && [ "$passes" -ge 2 ] && can_commit; then
                record committed
                if [ "$scope" = n4 ] && [ "$VALIDATE_PDU" = 1 ]; then
                    sh /session-check.sh || echo "LAB: new PDU check failed"
                fi
                break
            fi
            ;;
    esac
done
