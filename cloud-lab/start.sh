#!/bin/sh
set -eu
umask 077
db=$(getent ahostsv4 mongo | awk 'NR==1 {print $1}')
test -n "$db"
cd /tmp
set --
trial=0
drill=${LAB_N6_DRILL:-0}
n4=${LAB_N4_DRILL:-0}
validate=0
n4_probes=12
challenge=${LAB_CHALLENGE:-0}
assure=${LAB_ASSURANCE:-0}
rehearsal=${LAB_REHEARSAL:-0}
case "$rehearsal:$challenge:$assure" in
    0:*|dnn:n6:0|target:n6:0) ;;
    *) echo "Rehearsal requires a separate single-UE N6 guest" >&2; exit 1 ;;
esac
case "$assure:$challenge" in
    0:*) ;;
    1:n4|1:n6) cp /nr-cli /lab/assurance.sh /profile/fresh.yaml . ;;
    *) echo "Fresh UE checks require an isolated trial" >&2; exit 1 ;;
esac
case "$challenge:$drill:$n4" in
    0:*) ;;
    n4:0:0) n4=repair ;;
    n6:0:0) drill=repair ;;
    *) echo "Choose one isolated trial" >&2; exit 1 ;;
esac
if [ "$n4" = warmup ] && [ "$drill" = 0 ]; then
    # Let the previous guest age out of the two-minute restart check.
    n4=repair
    n4_probes=62
fi
if [ "$n4" = validate ] && [ "$drill" = 0 ]; then
    n4=repair
    validate=1
    cp /nr-cli /lab/session-check.sh .
fi
case "$n4:$drill" in
    0:0|0:1) ;;
    repair:0|0:repair)
        channel=n6
        if [ "$n4" = repair ]; then channel=n4; fi
        trial=$(od -An -N6 -tu8 /dev/urandom | tr -d ' ')
        if [ "$rehearsal" = 0 ]; then
            mkfifo "/tmp/$channel.in" "/tmp/$channel.out"
            set -- -serial "pipe:/tmp/$channel"
        fi
        ;;
    *) echo "Select one exercise. LAB_N4_DRILL supports 0, repair, warmup or validate. LAB_N6_DRILL supports 0, 1 or repair." >&2; exit 1 ;;
esac
# Append only this lab's generated UE profile in volatile storage.
test -s /profile/ue.yaml
cp /profile/ue.yaml /lab/gnb.yaml /lab/events.sh /lab/repair.sh /lab/n4.sh .
# Fixed negative control. Only the disposable guest's volatile copy changes.
if [ "$rehearsal" = dnn ]; then
    sed -i "s/^    apn: 'internet'$/    apn: 'labtest'/" ue.yaml
    grep -qx "    apn: 'labtest'" ue.yaml
fi
if [ "$challenge" != 0 ]; then cp /lab/trial-probe.sh .; fi
cp /lab/init.sh init
chmod 700 init
cp /guest.cpio /tmp/boot.cpio
{
    printf '%s\n' init ue.yaml gnb.yaml events.sh repair.sh n4.sh
    if [ "$challenge" != 0 ]; then echo trial-probe.sh; fi
    if [ "$assure" = 1 ]; then printf '%s\n' nr-cli assurance.sh fresh.yaml; fi
    if [ "$validate" = 1 ]; then printf '%s\n' nr-cli session-check.sh; fi
} | cpio -o -H newc >> /tmp/boot.cpio

# Software emulation needs neither host SCTP, host TUN nor privileged Docker.
exec qemu-system-x86_64 \
    -machine pc,accel=tcg -cpu max -smp 2 -m 1536 \
    -nodefaults -no-reboot -display none -serial stdio "$@" \
    -kernel /kernel -initrd /tmp/boot.cpio \
    -append "console=ttyS0 quiet panic=1 DB_ADDR=$db N6_DRILL=$drill N4_DRILL=$n4 N4_PROBES=$n4_probes LAB_TRIAL=$trial VALIDATE_PDU=$validate CHALLENGE=$challenge ASSURE=$assure REHEARSAL=$rehearsal" \
    -netdev user,id=mgmt,hostfwd=tcp::9091-:9091,hostfwd=tcp::9092-:9092,hostfwd=tcp::9093-:9093,hostfwd=tcp::9094-:9094,hostfwd=tcp::9095-:9095 \
    -device virtio-net-pci,netdev=mgmt
