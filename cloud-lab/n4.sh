#!/bin/sh
# Sourced only by the isolated guest. Both /32s belong exclusively to PFCP.
[ "${N4_DRILL:-}" = repair ] && [ "$(hostname)" = corescope ] &&
    [ -d /sys/class/net/n3 ] && [ -c /dev/ttyS1 ] || exit 1

prepare_n4() {
    # When the aliases are absent, the test subnet terminates at an
    # unnumbered guest veth. It cannot use the management default route.
    /sbin/ip link add n4-lab type veth peer name n4-end
    /sbin/ip link set n4-lab up
    /sbin/ip link set n4-end up
    /sbin/ip route add 198.18.0.12/30 dev n4-lab
    restore_n4
    sed -i '/^  pfcp:/,/^  gtpc:/ {s/127\.0\.0\.4/198.18.0.13/; s/127\.0\.0\.7/198.18.0.14/;}' etc/open5gs/smf.yaml
    sed -i '/^  pfcp:/,/^  gtpu:/s/127\.0\.0\.7/198.18.0.14/' etc/open5gs/upf.yaml
}

restore_n4() {
    /sbin/ip addr replace 198.18.0.13/32 dev lo
    /sbin/ip addr replace 198.18.0.14/32 dev lo
}

isolated_n4() {
    ! /sbin/ip -4 addr show dev lo | grep -Eq '198\.18\.0\.1[34]/32'
}

change_n4() {
    if [ "$1" = 1 ]; then
        /sbin/ip addr del 198.18.0.13/32 dev lo
        /sbin/ip addr del 198.18.0.14/32 dev lo
        isolated_n4 || exit 1
        echo "LAB: private N4 path isolated"
    else
        restore_n4
        echo "LAB: private N4 path restored"
    fi
}

# Both daemons must have reported the transition in this exercise. For
# recovery, the probe must have started after both association messages.
both_reported() {
    for peer in pfcp upf_pfcp; do
        up=$(cat "/run/events/${peer}_up") || return 1
        [ -f "/run/events/${peer}_down" ] || return 1
        down=$(cat "/run/events/${peer}_down") || return 1
        if [ "$1" = down ]; then
            [ "$down" -ge "$changed" ] && [ "$down" -gt "$up" ] || return 1
        else
            [ "$down" -lt "$changed" ] && [ "$up" -ge "$changed" ] && [ "$up" -lt "$2" ] || return 1
        fi
    done
}
