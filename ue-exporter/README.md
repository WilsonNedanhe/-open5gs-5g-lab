# Open5GS UE exporter

The exporter exposes non-secret subscriber inventory for Prometheus on
127.0.0.1:9100. It reads the Open5GS MongoDB subscriber collection and never
exports K or OPC values.

## Run in WSL

From the observability checkout:

```bash
/home/wealsy23/5g-observability/ue-exporter/start-exporter.sh
```

The startup script is safe to run repeatedly. It reuses an existing process or
an already-listening port, writes its PID to `exporter.pid`, and appends output
to `exporter.log`.

For this WSL user, `~/.bashrc` calls the script on terminal startup, so the
exporter is restored when a WSL shell opens. The script and exporter source are
included in this repository under `ue-exporter/` for reference and reuse.
