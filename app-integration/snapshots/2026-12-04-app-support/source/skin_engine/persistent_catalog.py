"""Immutable catalog releases, atomic publication and explicit rollback.

The execute adapter is parameterized PostgreSQL (RDS Data API in deployment).
Reader credentials cannot publish. No DB-error fallback to stale artifacts.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import json
from typing import Any

from .catalog_verification import digest, database_verification_scope, observation_current
from .config_loader import load


def rows(result):
    result = json.loads(result.get("formattedRecords") or "[]")
    for row in result:
        for key in ("metadata", "manifest", "provenance", "entry"):
            if isinstance(row.get(key), str):
                row[key] = json.loads(row[key])
    return result


def make_release(catalog: dict, verdicts: dict, provenance: dict) -> dict:
    metadata = {k: deepcopy(v) for k, v in catalog.items() if k != "products"}
    revisions = []
    seen = set()
    for entry in catalog["products"]:
        pid = entry["product"]["product_id"]
        if not isinstance(pid, str) or not pid or pid in seen:
            raise ValueError("invalid or duplicate catalog identity")
        seen.add(pid)
        verdict = verdicts[pid]
        if verdict not in {"LEGACY_OWNER", "PASS", "REVIEW", "FAIL"}:
            raise ValueError("invalid verdict")
        if (verdict == "LEGACY_OWNER") != (entry["product"].get("verified_by_owner") is True):
            raise ValueError("owner provenance mismatch")
        body = {"product_id": pid, "entry": deepcopy(entry), "verdict": verdict,
                "provenance": deepcopy(provenance)}
        revisions.append({**body, "revision_id": digest(body)})
    revisions.sort(key=lambda r: r["product_id"])
    manifest = [{"product_id": r["product_id"], "revision_id": r["revision_id"]} for r in revisions]
    # Preserve original order separately: no array/order information is discarded.
    meta = {"catalog": metadata, "product_order": [e["product"]["product_id"] for e in catalog["products"]]}
    body = {"metadata": meta, "manifest": manifest, "provenance": deepcopy(provenance)}
    return {**body, "release_id": digest(body), "revisions": revisions}


class CatalogRepository:
    def __init__(self, execute, begin=None, commit=None, rollback=None):
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback

    def _json_payload(self, sql, parameters, transaction_id=None):
        """Bound each Data API result row, including large Unicode JSONB entries.

        Chunk immutable records, not the source payload. Nothing is truncated or
        re-normalized; all fragments are reassembled before integrity checks.
        """
        config=load('persistent_catalog')
        chunks=[]
        start=1
        total=None
        while total is None or start<=total:
            result=rows(self.execute(f"SELECT substring(payload FROM CAST(:chunk_start AS integer) FOR CAST(:chunk_size AS integer)) AS fragment, length(payload) AS total FROM ({sql}) AS payload_source",
                {**parameters,'chunk_start':start,'chunk_size':config['transport_chunk_chars']}, transaction_id=transaction_id,formatted=True))
            if len(result)!=1 or not isinstance(result[0].get('fragment'),str):
                raise RuntimeError('catalog payload missing')
            length=int(result[0]['total'])
            if length>config['maximum_page_chars'] or (total is not None and total!=length):
                raise RuntimeError('catalog payload size/integrity guard')
            total=length
            fragment=result[0]['fragment']
            if not fragment:
                raise RuntimeError('catalog payload truncated')
            chunks.append(fragment)
            start+=len(fragment)
        return json.loads(''.join(chunks))

    def current_id(self, *, transaction_id=None, lock=False):
        result = rows(self.execute("SELECT release_id FROM catalog.head WHERE singleton=true"
                                  + (" FOR UPDATE" if lock else ""),
                                  transaction_id=transaction_id, formatted=True))
        if len(result) != 1:
            raise RuntimeError("catalog head missing")
        return result[0]["release_id"]

    def read(self, release_id=None, *, transaction_id=None):
        release_id = release_id or self.current_id()
        if not release_id:
            raise RuntimeError("catalog not seeded")
        release = self._json_payload("SELECT jsonb_build_object('metadata',metadata,'manifest',manifest,'provenance',provenance)::text AS payload FROM catalog.release WHERE release_id=:id",
                                     {'id':release_id},transaction_id)
        if digest(release) != release_id:
            raise RuntimeError("catalog release integrity failure")
        manifest = release["manifest"]
        if len(manifest) > load("persistent_catalog")["maximum_products"]:
            raise RuntimeError("catalog size guard")
        revisions = {}
        # Stable release_id across all pages; a concurrent publish cannot mix rows.
        size = load("persistent_catalog")["page_size"]
        for offset in range(0, len(manifest), size):
            result = self._json_payload("""SELECT COALESCE(jsonb_agg(to_jsonb(page) ORDER BY page.product_id COLLATE "C"),'[]'::jsonb)::text AS payload FROM (SELECT r.product_id, r.entry, r.verdict, r.provenance, r.revision_id
                FROM catalog.release_item i JOIN catalog.revision r ON r.revision_id=i.revision_id
                WHERE i.release_id=:id ORDER BY i.product_id COLLATE "C" LIMIT :limit OFFSET :offset) AS page""",
                {"id": release_id, "limit": size, "offset": offset}, transaction_id)
            if len(result) != len(manifest[offset:offset+size]):
                raise RuntimeError("catalog incomplete page")
            for row, expected in zip(result, manifest[offset:offset+size]):
                body = {k: v for k, v in row.items() if k != "revision_id"}
                if digest(body) != row["revision_id"] or any(row[k] != expected[k] for k in expected):
                    raise RuntimeError("catalog revision integrity failure")
                revisions[row["product_id"]] = row
        order = release["metadata"]["product_order"]
        if len(set(order)) != len(order) or set(order) != set(revisions):
            raise RuntimeError("catalog order integrity failure")
        return {**deepcopy(release["metadata"]["catalog"]),
                "products": [revisions[pid]["entry"] for pid in order]}, revisions

    def publish(self, release, *, expected_head, operation="publish"):
        if operation not in {"publish", "rollback"}:
            raise ValueError("invalid publication operation")
        if operation == "publish":
            payload = {"products": [r["entry"] for r in release["revisions"]]}
            by_id = {e["product"]["product_id"]: e for e in payload["products"]}
            payload = {**release["metadata"]["catalog"], "products": [by_id[p] for p in release["metadata"]["product_order"]]}
            rebuilt = make_release(payload, {r["product_id"]: r["verdict"] for r in release["revisions"]}, release["provenance"])
            if rebuilt != release:
                raise ValueError("invalid release integrity")
        tx = self.begin()
        try:
            current = self.current_id(transaction_id=tx, lock=True)
            if current != expected_head:
                raise ValueError("concurrent catalog update; re-read before publishing")
            if operation == "publish":
                self.execute("""INSERT INTO catalog.release(release_id,metadata,manifest,provenance)
                    VALUES(:id,CAST(:metadata AS jsonb),CAST(:manifest AS jsonb),CAST(:provenance AS jsonb))
                    ON CONFLICT DO NOTHING""", {"id": release["release_id"], **{
                        k: json.dumps(release[k], ensure_ascii=False) for k in ("metadata","manifest","provenance")}},
                    transaction_id=tx)
                for row in release["revisions"]:
                    self.execute("""INSERT INTO catalog.revision(revision_id,product_id,entry,verdict,provenance)
                        VALUES(:rid,:pid,CAST(:entry AS jsonb),:verdict,CAST(:provenance AS jsonb))
                        ON CONFLICT DO NOTHING""", {"rid": row["revision_id"], "pid": row["product_id"],
                            "entry": json.dumps(row["entry"], ensure_ascii=False), "verdict": row["verdict"],
                            "provenance": json.dumps(row["provenance"], ensure_ascii=False)}, transaction_id=tx)
                    self.execute("""INSERT INTO catalog.release_item(release_id,product_id,revision_id)
                        VALUES(:id,:pid,:rid) ON CONFLICT DO NOTHING""", {"id": release["release_id"],
                            "pid": row["product_id"], "rid": row["revision_id"]}, transaction_id=tx)
            # Validate the stored rows too: ON CONFLICT must never conceal a
            # corrupt existing row or incomplete previous import before cutover.
            self.read(release["release_id"], transaction_id=tx)
            self.execute("UPDATE catalog.head SET release_id=:id, changed_at=now() WHERE singleton=true",
                         {"id": release["release_id"]}, transaction_id=tx)
            self.execute("""INSERT INTO catalog.publication_event(previous_release,next_release,operation)
                VALUES(NULLIF(:previous,''),:next,:operation)""", {"previous": current or "",
                    "next": release["release_id"], "operation": operation}, transaction_id=tx)
            self.commit(tx)
        except Exception:
            self.rollback(tx)
            raise

    def rollback_to(self, release_id, *, expected_head):
        self.read(release_id)  # Integrity-check before switching, never delete history.
        self.publish({"release_id": release_id}, expected_head=expected_head, operation="rollback")

    def record_discovery(self, job_ref, state, evidence):
        if state not in load("persistent_catalog")["discovery_states"]:
            raise ValueError("invalid discovery state")
        record = {"job_ref": job_ref, "state": state, "evidence": evidence}
        self.execute("""INSERT INTO catalog.discovery_event(event_hash,job_ref,state,evidence)
            VALUES(:hash,:job,:state,CAST(:evidence AS jsonb)) ON CONFLICT DO NOTHING""",
            {"hash": digest(record), "job": job_ref, "state": state, "evidence": json.dumps(evidence, ensure_ascii=False)})

    @contextmanager
    def runtime_catalog(self):
        catalog, revisions = self.read()
        config = load("persistent_catalog")
        accepted, hashes = [], set()
        for entry in catalog["products"]:
            product = entry["product"]
            row = revisions[product["product_id"]]
            if row["verdict"] == "LEGACY_OWNER" and product.get("verified_by_owner") is True:
                accepted.append(entry)
            elif (row["verdict"] == "PASS" and config["automatic_recommendation_enabled"] is True
                  and config["owner_decision_ref"] and config["audit_sample_rate"] is not None
                  and product.get("source_url") in config["allowed_auto_sources"]
                  and product.get("category") in config["allowed_auto_categories"]
                  and observation_current(product.get("automation_evidence", {}).get("observed_at"), config["observation_policy"])
                  and row["provenance"].get("policy_sha256") == digest(config)):
                accepted.append(entry)
                hashes.add(digest(entry))
        with database_verification_scope(hashes):
            yield {**catalog, "products": accepted}
