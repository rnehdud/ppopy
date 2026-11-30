from ..kb_preview.app_bridge import digest


def scope_stamp(uid, doc, base, judges, role, day):
    return digest([uid, doc["revision"], doc["portfolio_revision"], doc["portfolio_fingerprint"], doc["rows"],
                      doc["context"], doc["context_confirmation"], doc["morning_water_only"],
                      base, [j.versions for j in judges.values() if j.role == role], day.isoformat()])
