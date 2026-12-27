// Runs only against the dedicated lab MongoDB. Never print the UE profile.
const fs = require("fs");
const crypto = require("crypto");
const imsi = "999700000000001";
const secret = () => crypto.randomBytes(16).toString("hex");
const ambr = { uplink: { value: 100, unit: 2 }, downlink: { value: 100, unit: 2 } };

db.subscribers.updateOne({ imsi }, {
  $setOnInsert: {
    imsi, schema_version: 1, subscriber_status: 0, access_restriction_data: 32,
    network_access_mode: 0, subscribed_rau_tau_timer: 12, ambr,
    security: { k: secret(), opc: secret(), amf: "8000", sqn: NumberLong(1) },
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
  .replace("@IMSI@", imsi).replace("@K@", security.k).replace("@OPC@", security.opc);
fs.writeFileSync("/profile/ue.tmp", profile, { mode: 0o600 });
fs.chownSync("/profile/ue.tmp", 65534, 65534);
fs.renameSync("/profile/ue.tmp", "/profile/ue.yaml");
print("Provisioned one private lab UE");
