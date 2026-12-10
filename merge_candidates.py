#!/usr/bin/env python3
"""Merge extracted GI insurance candidates into data.json, preserving existing records."""
import json, pathlib, datetime
CANDIDATES=pathlib.Path("data/gi_insurance_candidates.json")
DB=pathlib.Path("data.json")
def read(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
def main():
    cand=read(CANDIDATES,{"records":[]})
    db=read(DB,{"schema_version":"1.0","updated_at":"","records":[]})
    if isinstance(db,list): db={"schema_version":"1.0","updated_at":"","records":db}
    if not isinstance(db,dict): raise ValueError("data.json must be JSON object or list")
    rows=db.setdefault("records",[])
    if not isinstance(rows,list): raise ValueError('records must be a list')
    known={str(r.get("source_candidate_id")) for r in rows if isinstance(r,dict) and r.get("source_candidate_id")}
    added=0
    for c in cand.get("records",[]):
        if not isinstance(c,dict): continue
        cid=str(c.get("id") or "")
        if not cid or cid in known: continue
        rows.append({
          "product_name":c.get("product_name_candidate") or "",
          "manufacturer":c.get("manufacturer_candidate") or "",
          "insurance_start_date":c.get("effective_date_candidate") or "",
          "category":c.get("insurance_category_candidate") or "",
          "function_category":"",
          "reimbursement_price":c.get("price_yen_candidate"),
          "gi_taxonomy":", ".join(c.get("gi_terms_matched") or []),
          "related_billing_item":"",
          "source_url":c.get("source_url") or "",
          "updated_at":c.get("collected_at") or "",
          "source_candidate_id":cid,
          "review_status":"要確認（自動抽出候補）",
          "source_context":c.get("source_context") or "",
          "notice_title":c.get("notice_title") or ""
        })
        known.add(cid); added+=1
    db["schema_version"]="1.1"
    db["updated_at"]=datetime.datetime.now(datetime.timezone.utc).isoformat()
    DB.write_text(json.dumps(db,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"追加候補: {added}件 / DB総数: {len(rows)}件")
    print("自動抽出候補は要確認ステータスです。")
if __name__=="__main__": main()
