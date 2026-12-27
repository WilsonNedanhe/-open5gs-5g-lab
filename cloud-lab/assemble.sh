#!/bin/sh
# Run in the pinned Open5GS image. Use its matching runtime and configuration.
set -eu
mkdir -p /guest/bin /guest/etc /guest/opt
cp -a /opt/open5gs /guest/opt/
cp /bin/ip /guest/bin/
ldd /bin/ip /opt/open5gs/bin/open5gs-* /opt/open5gs/lib/freeDiameter/*.fdx |
    awk '$2=="=>" && $3 ~ /^\/(usr\/)?lib/ {print $3}' |
    sort -u | xargs cp -L --parents -t /guest
cp -L --parents /lib64/ld-linux-x86-64.so.2 /lib/x86_64-linux-gnu/libnss_files.so.2 /guest/
cp /etc/protocols /etc/services /guest/etc/
printf 'hosts: files\n' > /guest/etc/nsswitch.conf
echo "127.0.0.1 localhost" > /guest/etc/hosts

# The image normally uses one container per NF. Give each its own loopback
# address instead. Only the four metrics listeners bind the guest NIC.
cd /guest/opt/open5gs/etc/open5gs
for pair in nrf:10 scp:200 amf:5 smf:4 upf:7 pcf:13 udm:12 udr:20 ausf:11 bsf:15 nssf:14; do
    nf=${pair%:*}
    addr=127.0.0.${pair#*:}
    echo "$addr $nf" >> /guest/etc/hosts
    sed -i -e '/^#/d' -e '/^[[:space:]]*#/d' \
        -e "s/dev: eth0/address: $addr/" \
        -e 's/address: upf/address: 127.0.0.7/' \
        -e 's|http://nrf:|http://127.0.0.10:|g' \
        -e 's|http://scp:|http://127.0.0.200:|g' "$nf.yaml"
done
for pair in amf:9091 smf:9092 upf:9093 pcf:9094; do
    sed -i "/^  metrics:/,/port: 9090/{s/address: 127.0.0.[0-9]*/address: 10.0.2.15/;s/9090/${pair#*:}/;}" "${pair%:*}.yaml"
done
# 5G standalone, no external Diameter peers or public DNS.
sed -i '/^ConnectPeer/d' ../freeDiameter/smf.conf
sed -i '/^  dns:/,/^  mtu:/c\  dns: [192.0.2.2]\n  mtu: 1400' smf.yaml
sed -i '/subnet: 2001:db8:/,+1d' smf.yaml upf.yaml
