// Runs only against the dedicated lab MongoDB. Never print the UE profile.
const fs = require("fs");
const crypto = require("crypto");
const secret = () => crypto.randomBytes(16).toString("hex");
const ambr = { uplink: { value: 100, unit: 2 }, downlink: { value: 100, unit: 2 } };

function provision(imsi, file) {
  db.subscribers.updateOne({ imsi }, {
    $setOnInsert: {
      imsi, schema_version: 1, subscriber_status: 0, access_restriction_data: 32,
      network_access_mode: 0, subscribed_rau_tau_timer: 12, ambr,
      security: { k: secret(), opc: secret(), amf: "8000", sqn: NumberLong("1") },
      slice: [{
        sst: 1, default_indicator: true,
        session: [{
          name: "internet", type: 1, ambr, pcc_rule: [],
          qos: { index: 9, arp: { priority_level: 8, pre_emption_capability: 1, pre_emption_vulnerability: 1 } }
        }]
      }]
    }
  }, { upsert: true });

  const { security } = db.subscribers.findOne({ imsi });
  const profile = fs.readFileSync("/seed/ue.yaml.in", "utf8")
    .replace("@IMEI@", file === "ue" ? "356938035643803" : "356938035643811")
    .replace("@IMEISV@", file === "ue" ? "4370816125816151" : "4370816125816251")
    .replace("@IMSI@", imsi).replace("@K@", security.k).replace("@OPC@", security.opc);
  fs.writeFileSync(`/profile/${file}.tmp`, profile, { mode: 0o600 });
  fs.chownSync(`/profile/${file}.tmp`, 65534, 65534);
  fs.renameSync(`/profile/${file}.tmp`, `/profile/${file}.yaml`);
}

provision("999700000000001", "ue");
if (process.env.LAB_ASSURANCE === "1") {
  provision("999700000000002", "fresh");
  print("Provisioned the isolated test subscriber");
}
print("Provisioned the original private lab UE");
