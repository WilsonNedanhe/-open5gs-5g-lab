#!/bin/sh
set -eu
kernel=$(ls /lib/modules)
cp "/boot/vmlinuz-$kernel" /kernel
mkdir -p /guest/modules
for module in sctp tun veth virtio_pci virtio_net; do
    modprobe -S "$kernel" --show-depends "$module"
done | awk '$1=="insmod" && !seen[$2]++ {print $2}' > /deps
while read -r file; do
    cp "$file" /guest/modules/
    basename "$file" >> /guest/modules/order
done < /deps

cd /guest
mkdir -p dev proc sys run tmp var/log var/run
cp /bin/busybox bin/
ln -s busybox bin/sh
find . -print0 | cpio --null -o -H newc > /guest.cpio
