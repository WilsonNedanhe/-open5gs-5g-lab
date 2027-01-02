#!/bin/sh
# Only inside the disposable challenge guest. No management port or public route.
set -eu
[ "$(hostname)" = corescope ] && [ "$LAB_TRIAL" -gt 0 ] || exit 1
case "$CHALLENGE:$N4_DRILL:$N6_DRILL" in
    n4:repair:0|n6:0:repair) ;;
    *) exit 1 ;;
esac
mkdir /run/dn-http
/sbin/ip netns exec dn httpd -p 192.0.2.2:8089 -h /run/dn-http
/sbin/ip -n ue route add 192.0.2.2/32 dev uesimtun0

# A new payload for each read prevents a cached response from passing.
request() {
    started=$(date +%s)
    expected="$LAB_TRIAL-$1-$started"
    echo "$expected" > /run/dn-http/check
    actual=$(/sbin/ip netns exec ue timeout 6 wget -q -O - http://192.0.2.2:8089/check) || return 1
    [ "$actual" = "$expected" ]
}
publish_checks() {
    {
        echo "corescope_challenge_id{scope=\"$CHALLENGE\"} $LAB_TRIAL"
        echo "corescope_challenge_baseline_seconds $baseline"
        echo "corescope_challenge_first_seconds $first"
        echo "corescope_challenge_second_seconds $second"
        echo "corescope_challenge_failed $failed"
        if [ -n "${confirmed:-}" ]; then
            echo "corescope_rehearsal_confirmed_seconds{trial=\"$LAB_TRIAL\"} $confirmed"
        fi
    } > /run/challenge.next
    mv /run/challenge.next /run/challenge.prom
}
sleep 5
request baseline || { echo "LAB: HTTP baseline failed"; exit 1; }
baseline=$started
first=0
second=0
failed=0
if [ "${REHEARSAL:-0}" = target ]; then
    sleep 6
    request confirmation || exit 1
    confirmed=$started
    publish_checks
    exit 0
fi
publish_checks
echo "LAB: trial HTTP baseline passed"
until grep -qs 'stage="committed"' /run/repair.prom; do sleep 2; done
sleep 2
if request first; then first=$started; else failed=1; fi
publish_checks
sleep 6
if request second; then second=$started; else failed=1; fi
publish_checks
echo "LAB: post-commit HTTP checks finished, failed=$failed"
