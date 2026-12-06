import re
from urllib.parse import urlparse

SCAM_PATTERNS = [
    r"@gmail\.com", r"@yahoo\.com", r"@hotmail\.com",
    r"whatsapp\s*only", r"pay\s*registration\s*fee", r"@okaxis", r"@oksbi", r"@paytm"
]

TRUSTED_ATS_DOMAINS = (
    "boards.greenhouse.io", "job-boards.greenhouse.io",
    "jobs.lever.co", "jobs.ashbyhq.com", "myworkdayjobs.com"
)

def verify_and_score_job(job: dict, official_domain: str) -> tuple[bool, int, str]:
    """
    Returns: (is_valid, trust_score, rejection_reason)
    """
    apply_url = job.get("apply_url", "").strip()
    title = job.get("title", "")
    description = job.get("description", "")
    category = job.get("category", "")
    advt_number = job.get("advt_number", "")

    # Gate 1: Official Domain Whitelist Check
    parsed = urlparse(apply_url)
    host = parsed.netloc.lower()
    if parsed.scheme != "https" or not host:
        return False, 0, "Invalid or non-HTTPS apply URL"

    domain_match = (
        host == official_domain
        or host.endswith("." + official_domain)
        or host.endswith(TRUSTED_ATS_DOMAINS)
    )
    if not domain_match:
        return False, 0, f"Domain mismatch: {host} not in {official_domain}"

    # Gate 2: Govt / PSU Official Domain & Advt Check
    if category in ("PSU", "GOVT"):
        if not (host.endswith(".gov.in") or host.endswith(".nic.in") or host.endswith(official_domain)):
            return False, 0, "Unverified PSU/Govt domain"
        if not advt_number and not apply_url.lower().endswith(".pdf"):
            return False, 0, "Missing official Advt. No. or official PDF link"

    # Gate 3: Scam Red-Flag Pattern Blocker
    combined_text = f"{title} {description}".lower()
    for pattern in SCAM_PATTERNS:
        if re.search(pattern, combined_text):
            return False, 0, f"Blocked scam pattern: {pattern}"

    # Gate 4: Compute Trust Score (0-100)
    score = 70
    if host.endswith((".gov.in", ".nic.in", ".ac.in", ".edu.in")):
        score += 20
    elif host.endswith(official_domain) or host.endswith(TRUSTED_ATS_DOMAINS):
        score += 15
    if apply_url.lower().endswith(".pdf") or advt_number:
        score += 10

    return True, min(score, 100), "VERIFIED"
