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
    if [ -n "${serial_reader:-}" ]; then kill "$serial_reader" 2>/dev/null || true; fi
    if [ "$scope" = n4 ]; then restore_n4; else echo 0 > "$setting"; fi
}
# An isolated challenge never injects a fault at boot. Only one matching
# command can start the existing bounded exercise on this guest.
if [ "${CHALLENGE:-0}" != 0 ]; then
    [ "$CHALLENGE" = "$scope" ] || exit 1
    # Keep partial serial frames in the kernel until the final newline.
    stty icanon -echo <&3
    IFS= read -r -t 1800 command <&3 || exit 1
    [ "$command" = "begin $trial" ] && [ -f /run/challenge.prom ] || exit 1
    # Keep serial reads out of the timed loop. An ash read timeout in
    # the middle of a frame must never discard the start of a decision.
    # One reader publishes complete lines, never a partial command.
    (
        n=1
        while [ "$n" -le 4 ] && IFS= read -r line <&3; do
            printf '%s\n' "$line" > /run/decision.next
            mv /run/decision.next "/run/decision.$n"
            n=$((n + 1))
        done
    ) &
    serial_reader=$!
    decision=1
fi
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
tick
start=$now
change 1
record pending
while true; do
    command=
    if [ -n "${serial_reader:-}" ]; then
        sleep 1
        if [ -f "/run/decision.$decision" ]; then
            IFS= read -r command < "/run/decision.$decision"
            decision=$((decision + 1))
        fi
    else
        IFS= read -r -t 1 command <&3 || command=
    fi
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
                # A separate, optional command can only start a new UE after commit.
                # This wait never touches the tentative lease or a pending fault.
                if [ "${ASSURE:-0}" = 1 ] && [ -n "${serial_reader:-}" ]; then
                    for i in $(seq 1 75); do
                        if [ -f "/run/decision.$decision" ]; then
                            IFS= read -r next < "/run/decision.$decision"
                            if [ "$next" = "assure $trial" ]; then touch /run/access.start; fi
                            break
                        fi
                        sleep 1
                    done
                fi
                if [ "$scope" = n4 ] && [ "$VALIDATE_PDU" = 1 ]; then
                    sh /session-check.sh || echo "LAB: new PDU check failed"
                fi
                break
            fi
            ;;
    esac
done
