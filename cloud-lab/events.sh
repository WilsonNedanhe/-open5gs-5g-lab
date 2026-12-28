#!/bin/sh
# Forward the original console locally. Only fixed event names and receipt
# times cross the guest boundary via Prometheus. Never export log text.
set -eu
directory=$1
while IFS= read -r line; do
    printf '%s\n' "$line"
    case "$line" in
        *'[ngap]'*'NG Setup procedure is successful'*) event=ng_setup ;;
        *'[ngap]'*'NG Setup procedure is failed'*) event=ng_failed ;;
        # Open5GS wraps the NF name inside brackets with ANSI color codes.
        *'PFCP associated '*'/smf/pfcp-sm.c:'*) event=pfcp_up ;;
        *'PFCP de-associated '*'/smf/pfcp-sm.c:'*|*'No Heartbeat from UPF'*'/smf/pfcp-sm.c:'*) event=pfcp_down ;;
        *'Registration complete '*'/amf/gmm-sm.c:'*) event=registered ;;
        *'[nas]'*'Initial Registration failed ['*) event=reg_reject ;;
        *'[nas]'*'Authentication Reject received'*) event=auth_reject ;;
        *'[nas]'*'PDU Session Establishment Reject received'*) event=pdu_reject ;;
        *'[Added] Number of UPF-Sessions is now '*'/upf/context.c:'*) event=upf_session ;;
        *'[nas]'*'PDU Session establishment is successful'*) event=pdu_active ;;
        'LAB: private N6 echo replies disabled') event=echo_disabled ;;
        'LAB: private N6 echo replies enabled') event=echo_enabled ;;
        'LAB: UE to N6 echo success=0') event=probe_lost ;;
        'LAB: UE to N6 echo success=1') event=probe_ok ;;
        *) continue ;;
    esac
    date +%s > "$directory/.next"
    mv "$directory/.next" "$directory/$event"
done
