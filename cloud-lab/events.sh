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
