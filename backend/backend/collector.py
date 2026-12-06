import hashlib
import os
import sys
from urllib.parse import urljoin
import httpx
import psycopg
from bs4 import BeautifulSoup
from anti_fake_shield import verify_and_score_job

DATABASE_URL = os.environ["DATABASE_URL"]

def make_hash(text: str) -> str:
    return hashlib.sha256(text.strip().lower().encode("utf-8")).hexdigest()

def fetch_greenhouse(client: httpx.Client, source: dict) -> list[dict]:
    resp = client.get(source["endpoint_url"], timeout=20)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        loc = (item.get("location") or {}).get("name", "Remote / Global")
        jobs.append({
            "title": item["title"],
            "organization": source["name"],
            "category": source["category"],
            "location": loc,
            "apply_url": item["absolute_url"],
            "advt_number": str(item["id"]),
            "description": ""
        })
    return jobs

def fetch_lever(client: httpx.Client, source: dict) -> list[dict]:
    resp = client.get(source["endpoint_url"], timeout=20)
    resp.raise_for_status()
    jobs = []
    for item in resp.json():
        loc = (item.get("categories") or {}).get("location", "Remote / Global")
        jobs.append({
            "title": item["text"],
            "organization": source["name"],
            "category": source["category"],
            "location": loc,
            "apply_url": item["hostedUrl"],
            "advt_number": str(item["id"]),
            "description": item.get("descriptionPlain", "")
        })
    return jobs

def fetch_psu_or_college_page(client: httpx.Client, source: dict) -> tuple[list[dict], str]:
    resp = client.get(source["endpoint_url"], timeout=25, follow_redirects=True)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(source["endpoint_url"], a["href"].strip())
        text = " ".join(a.get_text().split())
        if len(text) >= 12 and (href.lower().endswith(".pdf") or any(k in text.lower() for k in ("recruit", "advt", "faculty", "engineer", "trainee", "career", "post"))):
            links.append((text, href))

    page_fingerprint = make_hash(str(sorted(links)))
    if page_fingerprint == source["last_hash"]:
        return [], page_fingerprint  # No changes since last 3-day check

    jobs = [{
        "title": text[:200],
        "organization": source["name"],
        "category": source["category"],
        "location": "India",
        "apply_url": href,
        "advt_number": text[:60] if "advt" in text.lower() else "",
        "description": text
    } for text, href in links]

    return jobs, page_fingerprint

def run_cadence(cadence: str):
    inserted, blocked = 0, 0
    with psycopg.connect(DATABASE_URL) as conn, httpx.Client(headers={"User-Agent": "CareerRadarBot/1.0"}) as client:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, name, category, adapter_type, endpoint_url, official_domain, last_hash FROM sources WHERE is_active = TRUE AND cadence = %s",
                (cadence,)
            )
            rows = cur.fetchall()

        for row in rows:
            source = dict(zip(["id", "name", "category", "adapter_type", "endpoint_url", "official_domain", "last_hash"], row))
            try:
                new_hash = source["last_hash"]
                if source["adapter_type"] == "greenhouse":
                    raw_jobs = fetch_greenhouse(client, source)
                elif source["adapter_type"] == "lever":
                    raw_jobs = fetch_lever(client, source)
                else:
                    raw_jobs, new_hash = fetch_psu_or_college_page(client, source)

                active_hashes = []
                with conn.cursor() as cur:
                    for job in raw_jobs:
                        is_valid, score, reason = verify_and_score_job(job, source["official_domain"])
                        if not is_valid:
                            blocked += 1
                            continue

                        c_hash = make_hash(f"{job['organization']}|{job['title']}|{job['apply_url']}")
                        active_hashes.append(c_hash)
                        cur.execute("""
                            INSERT INTO jobs (source_id, canonical_hash, title, organization, category, location, apply_url, advt_number, trust_score, status, last_verified_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', NOW())
                            ON CONFLICT (canonical_hash) DO UPDATE
                            SET status = 'ACTIVE', trust_score = EXCLUDED.trust_score, last_verified_at = NOW()
                        """, (source["id"], c_hash, job["title"], job["organization"], job["category"], job["location"], job["apply_url"], job["advt_number"], score))
                        inserted += 1

                    # Mark disappeared jobs from ATS feeds as EXPIRED
                    if active_hashes and source["adapter_type"] in ("greenhouse", "lever"):
                        cur.execute(
                            "UPDATE jobs SET status = 'EXPIRED' WHERE source_id = %s AND canonical_hash != ALL(%s)",
                            (source["id"], active_hashes)
                        )

                    cur.execute(
                        "UPDATE sources SET last_hash = %s, last_checked_at = NOW() WHERE id = %s",
                        (new_hash, source["id"])
                    )
                conn.commit()
            except Exception as e:
                print(f"[ERROR] {source['name']}: {e}")

    print(f"[{cadence}] Processed: {inserted} verified | Blocked: {blocked}")

if __name__ == "__main__":
    cadence_arg = sys.argv[1] if len(sys.argv) > 1 else "5d"
    run_cadence(cadence_arg)
