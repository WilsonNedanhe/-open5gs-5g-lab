#!/bin/sh
# Single-use N6 exercise. Run ONLY inside the disposable guest's dn namespace.
set -eu
trial=$1
[ "${N6_DRILL:-}" = repair ] && [ "$trial" = "$N6_TRIAL" ] && [ "$trial" -gt 0 ] || exit 1
[ -d /sys/class/net/dn-peer ] || exit 1
setting=/proc/sys/net/ipv4/icmp_echo_ignore_all
[ "$(cat "$setting")" = 0 ] || exit 1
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
    printf 'corescope_repair_id %s\ncorescope_repair_stage_seconds{stage="%s"} %s\n' \
        "$trial" "$stage" "$changed" > /run/repair.next
    mv /run/repair.next /run/repair.prom
    echo "LAB: N6 trial $trial $stage"
}
replies() {
    echo "$1" > "$setting"
    [ "$(cat "$setting")" = "$1" ]
    if [ "$1" = 0 ]; then
        echo "LAB: private N6 echo replies enabled"
    else
        echo "LAB: private N6 echo replies disabled"
    fi
}

# A failed or interrupted exercise must leave the private test host healthy.
trap 'echo 0 > "$setting"' EXIT
trap 'exit 1' INT TERM HUP
tick
start=$now
replies 1
record pending
while true; do
    command=
    IFS= read -r -t 1 command <&3 || command=
    tick
    if [ -n "$command" ]; then
        case "$command" in
            "apply $trial"|"reject $trial"|"commit $trial"|"rollback $trial")
                echo "LAB: received N6 ${command%% *} during $stage" ;;
            *) echo "LAB: ignored mismatched N6 command" ;;
        esac
    fi
    if [ "$now" -ge $((start + 105)) ]; then
        replies 0
        break
    fi
    case "$stage" in
        pending)
            if [ "$now" -ge $((start + 60)) ]; then
                record expired
            elif [ "$command" = "reject $trial" ]; then
                record rejected
            elif [ "$command" = "apply $trial" ] && [ "$(cat "$setting")" = 1 ] &&
                 grep -qx 'corescope_ue_n6_success 0' /run/measurement; then
                replies 0
                record verifying
                deadline=$((now + 35))
                last=$changed
                passes=0
            fi
            ;;
        verifying)
            # Independently require two distinct local replies since apply.
            checked=$(awk '$1=="corescope_ue_n6_started_seconds" {print $2}' /run/measurement)
            if [ "$checked" -gt "$last" ]; then
                last=$checked
                if grep -qx 'corescope_ue_n6_success 1' /run/measurement; then
                    passes=$((passes + 1))
                else
                    passes=0
                fi
                echo "LAB: guest N6 verification $passes at $checked"
            fi
            if [ "$now" -ge "$deadline" ] || [ "$command" = "rollback $trial" ]; then
                replies 1
                record rolled_back
            elif [ "$command" = "commit $trial" ] && [ "$passes" -ge 2 ] &&
                 [ "$(cat "$setting")" = 0 ]; then
                record committed
                break
            fi
            ;;
    esac
done
