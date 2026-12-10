#!/usr/bin/env python3
"""Table-first parser for MHLW medical-device insurance notice PDFs. Candidates require review."""
import re,json,pathlib,hashlib,datetime,unicodedata
import pdfplumber
PDF_DIR=pathlib.Path("data/source_pdfs"); OUT=pathlib.Path("data")
TERMS=["内視鏡","消化器","胆道","胆管","膵","胃","食道","大腸","十二指腸","ERCP","EUS","ESD","EMR","EST","ステント","ドレナージ","消化管","生検","止血","結石","乳頭","ガイドワイヤ","スネア","バルーン","砕石","瘻孔","経鼻","PEG","PTBD","PTGBD"]
ALIASES={
"approval_number":["承認番号又は認証番号","承認番号","認証番号"],
"sales_name":["販売名"],"product_name":["製品名","製品(販売)名","製品（販売）名"],
"product_code":["製品コード","JANコード"],"applicant":["保険適用希望者","製造販売業者"],
"function_category":["特定診療報酬算定医療機器の区分","機能区分"],
"insurance_category":["決定区分","保険適用区分"],"price":["償還価格","材料価格","価格"]}
def clean(x): return re.sub(r"\s+"," ",unicodedata.normalize("NFKC",str(x or ""))).strip()
def norm(x): return re.sub(r"\s+","",clean(x)).replace("―","-")
def find_headers(row):
 cells=[clean(x) for x in row]; mapping={}
 for field,aliases in ALIASES.items():
  for i,c in enumerate(cells):
   if any(norm(a) in norm(c) for a in aliases): mapping[field]=i;break
 if "sales_name" not in mapping and "product_name" not in mapping:return None
 return mapping
def reiwa_date(text):
 m=re.search(r"令和\s*([元\d]+)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",text)
 if not m:return ""
 y=1 if m.group(1)=="元" else int(m.group(1))
 return f"{2018+y:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
def parse_table(table,notice,pdfname,page,date):
 if not table:return []
 hi=None; mapping=None
 for i,row in enumerate(table[:5]):
  mapping=find_headers(row or [])
  if mapping:hi=i;break
 if mapping is None:return []
 out=[];carry={}
 for row in table[hi+1:]:
  cells=[clean(x) for x in (row or [])]
  if not any(cells):continue
  item={k:(cells[idx] if idx<len(cells) else "") for k,idx in mapping.items()}
  for k in ["approval_number","sales_name","applicant","function_category","insurance_category"]:
   if item.get(k):carry[k]=item[k]
   elif k in carry:item[k]=carry[k]
  if not (item.get("sales_name") or item.get("product_name")):continue
  item.update({"effective_date":date,"notice_title":notice.get("title",pdfname),"notice_url":notice.get("url",""),"source_pdf":pdfname,"source_page":page,"raw_row":cells,"review_status":"needs_review"})
  blob=" ".join(item.get(k,"") for k in ["sales_name","product_name","applicant","function_category"])
  item["gi_terms_matched"]=[t for t in TERMS if t.lower() in blob.lower()]
  # Compatibility aliases consumed by the existing merge_candidates.py
  item["product_name_candidate"]=item.get("product_name") or item.get("sales_name") or ""
  item["manufacturer_candidate"]=item.get("applicant") or ""
  item["effective_date_candidate"]=item.get("effective_date") or ""
  item["insurance_category_candidate"]=item.get("insurance_category") or ""
  item["price_yen_candidate"]=item.get("price")
  item["source_url"]=item.get("notice_url") or ""
  item["collected_at"]=datetime.datetime.now(datetime.timezone.utc).isoformat()
  item["source_context"]=" | ".join(cells)
  item["id"]=hashlib.sha256((notice.get("url","")+"|"+pdfname+"|"+str(page)+"|"+json.dumps(cells,ensure_ascii=False)).encode()).hexdigest()[:18]
  out.append(item)
 return out
def main():
 OUT.mkdir(exist_ok=True); rows=[];gi=[];errors=[]
 manifest_path=OUT/"source_manifest.json"
 manifest=json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
 for pdf in sorted(PDF_DIR.glob("*.pdf")):
  notice=manifest.get(pdf.name,{"title":pdf.name,"url":""})
  try:
   with pdfplumber.open(str(pdf)) as doc:
    txt="\n".join(p.extract_text() or "" for p in doc.pages); date=reiwa_date(txt)
    for n,page in enumerate(doc.pages,1):
     for table in page.extract_tables() or []: rows.extend(parse_table(table,notice,pdf.name,n,date))
  except Exception as e:errors.append({"pdf":pdf.name,"error":str(e)})
 gi=[r for r in rows if r.get("gi_terms_matched")]
 meta={"generated_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),"parsed_rows":len(rows),"gi_candidates":len(gi),"note":"Auto-extracted candidate data; validate against cited source PDF."}
 (OUT/"gi_insurance_candidates.json").write_text(json.dumps({"metadata":meta,"records":gi},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 (OUT/"all_extracted_rows.json").write_text(json.dumps({"records":rows},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 (OUT/"parser_errors.json").write_text(json.dumps(errors,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"Extracted {len(rows)} rows; GI candidates {len(gi)}; errors {len(errors)}")
if __name__=="__main__":main()
