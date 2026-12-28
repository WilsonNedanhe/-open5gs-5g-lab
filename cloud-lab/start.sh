#!/bin/sh
set -eu
umask 077
db=$(getent ahostsv4 mongo | awk 'NR==1 {print $1}')
test -n "$db"
cd /tmp
set --
trial=0
case "${LAB_N6_DRILL:-0}" in
    0|1) drill=${LAB_N6_DRILL:-0} ;;
    repair)
        drill=repair
        trial=$(od -An -N6 -tu8 /dev/urandom | tr -d ' ')
        mkfifo /tmp/n6.in /tmp/n6.out
        set -- -serial pipe:/tmp/n6
        ;;
    *) echo "LAB_N6_DRILL must be 0, 1 or repair" >&2; exit 1 ;;
esac
# Append only this lab's generated UE profile in volatile storage.
test -s /profile/ue.yaml
cp /profile/ue.yaml /lab/gnb.yaml /lab/events.sh /lab/repair.sh .
cp /lab/init.sh init
chmod 700 init
cp /guest.cpio /tmp/boot.cpio
printf '%s\n' init ue.yaml gnb.yaml events.sh repair.sh | cpio -o -H newc >> /tmp/boot.cpio

# Software emulation needs neither host SCTP, host TUN nor privileged Docker.
exec qemu-system-x86_64 \
    -machine pc,accel=tcg -cpu max -smp 2 -m 1536 \
    -nodefaults -no-reboot -display none -serial stdio "$@" \
    -kernel /kernel -initrd /tmp/boot.cpio \
    -append "console=ttyS0 quiet panic=1 DB_ADDR=$db N6_DRILL=$drill N6_TRIAL=$trial" \
    -netdev user,id=mgmt,hostfwd=tcp::9091-:9091,hostfwd=tcp::9092-:9092,hostfwd=tcp::9093-:9093,hostfwd=tcp::9094-:9094,hostfwd=tcp::9095-:9095 \
    -device virtio-net-pci,netdev=mgmt
