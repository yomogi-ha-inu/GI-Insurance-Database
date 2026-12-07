#!/usr/bin/env python3
"""
GI Insurance Database collector.
Fetches MHLW R8 medical-device insurance applicability notice links,
downloads PDFs, extracts text, heuristically parses rows, and flags GI-related records.
Run: python collector.py
Dependencies: requests, beautifulsoup4, pdfplumber
"""
import re, json, hashlib, datetime, pathlib, urllib.parse
import requests
from bs4 import BeautifulSoup

OUT = pathlib.Path("data")
PDF_DIR = OUT / "source_pdfs"
OUT.mkdir(exist_ok=True)
PDF_DIR.mkdir(exist_ok=True)
# MHLW FY2026 revision page (monthly notices); maintain this URL if page structure changes.
SOURCE_URL = "https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/0000188411_00074.html"
GI_TERMS = [
    "内視鏡", "消化器", "胆道", "胆管", "膵", "胃", "食道", "大腸", "十二指腸",
    "ERCP", "EUS", "ESD", "EMR", "EST", "ステント", "ドレナージ", "消化管",
    "生検", "止血", "結石", "乳頭", "カテーテル", "ガイドワイヤ", "スネア",
    "バルーン", "砕石", "瘻孔", "経鼻", "PEG", "PTBD", "PTGBD"
]
HEADERS={"User-Agent":"GIInsuranceDatabaseCollector/0.1 (research tool)"}

def fetch_page(url):
    r=requests.get(url,headers=HEADERS,timeout=30)
    r.raise_for_status()
    # MHLW pages generally UTF-8
    r.encoding=r.apparent_encoding or "utf-8"
    return r.text

def find_notice_links(html):
    soup=BeautifulSoup(html,"html.parser")
    found=[]
    for a in soup.find_all("a",href=True):
        title=" ".join(a.get_text(" ",strip=True).split())
        href=urllib.parse.urljoin(SOURCE_URL,a["href"])
        context=" ".join(a.parent.get_text(" ",strip=True).split()) if a.parent else title
        if ".pdf" not in href.lower(): continue
        if "医療機器の保険適用について" not in title and "医療機器の保険適用について" not in context: continue
        # Exclude generic guidebook PDFs; keep monthly notification and corrections
        if "ガイドブック" in title: continue
        kind="correction" if ("訂正" in title or "差し替え" in title) else "notice"
        found.append({"title":title or context,"url":href,"kind":kind})
    # de-duplicate links
    unique={x["url"]:x for x in found}
    return list(unique.values())

def download_pdf(item):
    url=item["url"]
    name=hashlib.sha256(url.encode()).hexdigest()[:16]+".pdf"
    path=PDF_DIR/name
    if not path.exists():
        r=requests.get(url,headers=HEADERS,timeout=60)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError("PDF response did not look like a PDF: "+url)
        path.write_bytes(r.content)
    return path

def extract_pdf_text(path):
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("Install dependencies: pip install requests beautifulsoup4 pdfplumber")
    chunks=[]
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            txt=page.extract_text() or ""
            if txt: chunks.append(txt)
            # Tables are rendered into text often, but append table cells too for recall
            for table in page.extract_tables() or []:
                for row in table or []:
                    chunks.append(" | ".join((cell or "").replace("\n"," ") for cell in row))
    return "\n".join(chunks)

def parse_records(text, notice):
    """Conservative row-ish parsing: retain raw context; extracted fields remain review-needed."""
    lines=[re.sub(r"\s+"," ",x).strip() for x in text.splitlines()]
    lines=[x for x in lines if x]
    records=[]
    # Join wrapped lines until a probable product row starts; heuristics depend on PDF layout.
    # A record is created from lines containing GI terms, to avoid pretending all rows parsed perfectly.
    for i,line in enumerate(lines):
        hits=[term for term in GI_TERMS if term.lower() in line.lower()]
        if not hits: continue
        context=" ".join(lines[max(0,i-2):min(len(lines),i+3)])
        # Common Japanese notice fields: product name, company, category, code, price.
        company_match=re.search(r"([^\s|]{2,30}(?:株式会社|有限会社|合同会社))",context)
        price_match=re.search(r"(?:[¥￥]\s*)?([\d,]{3,})(?:\s*円)?",line)
        category_match=re.search(r"\b(A1|A2|B1|B2|C1|C2|R)\b",context,re.I)
        product=line
        # Strip likely table header-like content
        if len(product)>220: product=product[:220]
        source_hash=hashlib.sha256((notice["url"]+context).encode()).hexdigest()
        records.append({
            "id":source_hash[:16],
            "product_name_candidate":product,
            "manufacturer_candidate":company_match.group(1) if company_match else None,
            "insurance_category_candidate":category_match.group(1).upper() if category_match else None,
            "price_yen_candidate":int(price_match.group(1).replace(",","")) if price_match else None,
            "gi_terms_matched":hits,
            "effective_date_candidate":None,
            "notice_title":notice["title"],
            "notice_type":notice["kind"],
            "source_url":notice["url"],
            "source_context":context,
            "source_pdf":str(pathlib.Path("source_pdfs") / (hashlib.sha256(notice["url"].encode()).hexdigest()[:16]+".pdf")),
            "review_status":"needs_review",
            "collected_at":datetime.datetime.now(datetime.timezone.utc).isoformat()
        })
    return records

def main():
    html=fetch_page(SOURCE_URL)
    links=find_notice_links(html)
    all_records=[]
    errors=[]
    for item in links:
        try:
            pdf=download_pdf(item)
            text=extract_pdf_text(pdf)
            records=parse_records(text,item)
            all_records.extend(records)
            print(f"[OK] {item['title']}: {len(records)} GI-term candidates")
        except Exception as e:
            errors.append({"title":item["title"],"url":item["url"],"error":str(e)})
            print(f"[WARN] {item['title']}: {e}")
    # De-duplicate by ID and sort newest/collected
    unique={r["id"]:r for r in all_records}
    payload={
        "metadata":{"source_page":SOURCE_URL,"generated_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "record_count":len(unique),"note":"Candidates require human verification; not an authoritative coding or price database."},
        "records":list(unique.values())
    }
    (OUT/"gi_insurance_candidates.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    (OUT/"collection_errors.json").write_text(json.dumps(errors,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Saved {len(unique)} candidate records to {OUT/'gi_insurance_candidates.json'}; errors={len(errors)}")

if __name__=="__main__":
    main()
