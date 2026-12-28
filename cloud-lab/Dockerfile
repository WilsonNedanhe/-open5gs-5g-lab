FROM debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c AS base
RUN apt-get update && apt-get install -y --no-install-recommends \
    qemu-system-x86 cpio && rm -rf /var/lib/apt/lists/*

FROM base AS builder
RUN apt-get update && apt-get install -y --no-install-recommends \
    busybox-static iproute2 kmod linux-image-amd64 && rm -rf /var/lib/apt/lists/*

FROM gradiant/open5gs:2.7.6@sha256:d9d51b3a59ef7f19de46ee29e8372bd10b52a4cf2611e2869d88a6558639f008 AS core
USER root
COPY assemble.sh /
RUN sh /assemble.sh

FROM gradiant/ueransim:3.2.7@sha256:39987893b01f13094b44ce71b22ac86bc92a830d652c1b69d9844252d1a2f712 AS ran
USER root
# UERANSIM uses a different libc. Keep its loader and libraries separate.
RUN mkdir /ran && cp /usr/local/bin/nr-gnb /usr/local/bin/nr-ue /ran/ && \
    ldd /ran/nr-* | awk '$2=="=>" {print $3}' | sort -u | xargs cp -L -t /ran && \
    cp -L /lib64/ld-linux-x86-64.so.2 /ran/

FROM builder AS guest
RUN --mount=type=bind,from=core,source=/guest,target=/core \
    --mount=type=bind,from=ran,source=/ran,target=/ran \
    --mount=type=bind,target=/src \
    cp -a /core /guest && cp -a /ran /guest/ran && sh /src/pack.sh

FROM base
COPY --from=guest /guest.cpio /kernel /
COPY --from=ran /usr/local/bin/nr-cli /nr-cli
USER 65534:65534
ENTRYPOINT ["sh", "/lab/start.sh"]
