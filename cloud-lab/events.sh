#!/bin/sh
# Forward the original console locally. Only fixed event names and receipt
# times cross the guest boundary via Prometheus. Never export log text.
set -eu
directory=$1
quality=${2:-}
heartbeats=0
failures=0
setups=0
pending=
elapsed=
completed=

# Only numeric aggregates leave the single-UE guest. A failed attempt
# or overlapping/repeated request cannot produce an unambiguous duration.
publish_quality() {
    {
        printf 'corescope_pfcp_heartbeat_timeouts_total %s\n' "$heartbeats"
        printf 'corescope_registration_failures_total %s\n' "$failures"
        printf 'corescope_pdu_setups_total %s\n' "$setups"
        if [ -n "$elapsed" ]; then
            printf 'corescope_pdu_setup_seconds %s\n' "$elapsed"
            printf 'corescope_pdu_setup_observed_seconds %s\n' "$completed"
        fi
    } > "$quality.next"
    mv "$quality.next" "$quality"
}

setup_time() {
    # UERANSIM v3.2.7 timestamps have millisecond resolution. Discard
    # clock jumps, day boundaries and intervals beyond one minute.
    printf '%s\n%s\n' "$1" "$2" | awk '
        function millis(t, a) {
            split(t, a, /[:.]/)
            return ((a[1]*60 + a[2])*60 + a[3])*1000 + a[4]
        }
        NF != 2 || $1 !~ /^\[[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/ ||
          $2 !~ /^[0-2][0-9]:[0-5][0-9]:[0-5][0-9][.][0-9][0-9][0-9]$/ || substr($2,1,2)+0 > 23 { exit }
        NR == 1 { day=$1; start=millis($2) }
        NR == 2 && day == $1 {
            d=millis($2)-start
            if (d > 0 && d <= 60000) printf "%.3f", d/1000
        }'
}

observe_quality() {
    case "$line" in
        *'No Heartbeat from SMF'*'/upf/pfcp-sm.c:'*|*'No Heartbeat from UPF'*'/smf/pfcp-sm.c:'*)
            heartbeats=$((heartbeats + 1)) ;;
        *'[nas]'*'Initial Registration failed ['*)
            failures=$((failures + 1))
            pending= ;;
        *'[nas]'*'Sending PDU Session Establishment Request'*)
            if [ -n "$pending" ]; then pending=ambiguous; else pending=${line%%]*}; fi
            return ;;
        *'[nas]'*'Retransmitting PDU Session Establishment Request'*|*'[nas]'*'PDU Session Establishment Reject received'*)
            pending=
            return ;;
        *'[nas]'*'PDU Session Establishment Accept received'*)
            duration=$(setup_time "$pending" "${line%%]*}")
            pending=
            [ -n "$duration" ] || return 0
            elapsed=$duration
            completed=$(date +%s)
            setups=$((setups + 1)) ;;
        *) return ;;
    esac
    publish_quality
}

if [ -n "$quality" ]; then publish_quality; fi
while IFS= read -r line; do
    printf '%s\n' "$line"
    if [ -n "$quality" ]; then observe_quality; fi
    case "$line" in
        *'Ue requested DNN "'*'" Not Supported OR Not Subscribed in the Slice ('*'/amf/gmm-handler.c:'*)
            # Keep this receipt private to the isolated checks. Dotfiles
            # are excluded from the ordinary event exporter in init.sh.
            if [ "${ASSURE:-0}" = 1 ] || [ "${REHEARSAL:-0}" = dnn ]; then
                date +%s > "$directory/.next"
                mv "$directory/.next" "$directory/.dnn-warning"
            fi
            continue ;;
        *'[ngap]'*'NG Setup procedure is successful'*) event=ng_setup ;;
        *'[ngap]'*'NG Setup procedure is failed'*) event=ng_failed ;;
        # Open5GS wraps the NF name inside brackets with ANSI color codes.
        *'PFCP associated '*'/smf/pfcp-sm.c:'*) event=pfcp_up ;;
        *'PFCP associated '*'/upf/pfcp-sm.c:'*) event=upf_pfcp_up ;;
        *'PFCP de-associated '*'/upf/pfcp-sm.c:'*|*'No Heartbeat from SMF'*'/upf/pfcp-sm.c:'*) event=upf_pfcp_down ;;
        *'PFCP de-associated '*'/smf/pfcp-sm.c:'*|*'No Heartbeat from UPF'*'/smf/pfcp-sm.c:'*) event=pfcp_down ;;
        *'Registration complete '*'/amf/gmm-sm.c:'*) event=registered ;;
        *'[nas]'*'Initial Registration failed ['*) event=reg_reject ;;
        *'[nas]'*'Authentication Reject received'*) event=auth_reject ;;
        *'[nas]'*'PDU Session Establishment Reject received'*) event=pdu_reject ;;
        *'[Added] Number of UPF-Sessions is now 2 '*'/upf/context.c:'*) event=second_upf ;;
        *'[Added] Number of UPF-Sessions is now '*'/upf/context.c:'*) event=upf_session ;;
        *'[nas]'*'PDU Session establishment is successful PSI[2]'*) event=second_pdu ;;
        *'[nas]'*'PDU Session establishment is successful'*) event=pdu_active ;;
        'LAB: requesting a second PDU session') event=test_start ;;
        *'[nas]'*'Retransmitting PDU Session Establishment Request due to T3580 expiry'*) event=pdu_retry ;;
        'LAB: second PDU tunnel active') event=test_tunnel ;;
        'LAB: second PDU echo verified') event=test_echo ;;
        'LAB: second PDU released and original echo verified') event=test_complete ;;
        'LAB: new PDU check failed') event=test_failed ;;
        'LAB: private N6 echo replies disabled') event=echo_disabled ;;
        'LAB: private N6 echo replies enabled') event=echo_enabled ;;
        'LAB: private N4 path isolated') event=n4_isolated ;;
        'LAB: private N4 path restored') event=n4_restored ;;
        'LAB: UE to N6 echo success=0') event=probe_lost ;;
        'LAB: UE to N6 echo success=1') event=probe_ok ;;
        *) continue ;;
    esac
    date +%s > "$directory/.next"
    mv "$directory/.next" "$directory/$event"
done
