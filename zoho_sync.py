"""Zoho Books India integration helper for SB COLLECTION ARATHI (Org ID: 60096037496)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

ZOHO_BASE = "https://www.zohoapis.in/books/v3"
ZOHO_TOKEN_URL = "https://accounts.zoho.in/oauth/v2/token"
DEFAULT_ORG_ID = "60096037496"
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "data", "zoho_config.json")


def load_config():
    cfg = {"organization_id": DEFAULT_ORG_ID, "access_token": ""}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    for env_k, cfg_k in [
        ("ZOHO_ORG_ID", "organization_id"),
        ("ZOHO_CLIENT_ID", "client_id"),
        ("ZOHO_CLIENT_SECRET", "client_secret"),
        ("ZOHO_ACCESS_TOKEN", "access_token"),
        ("ZOHO_REFRESH_TOKEN", "refresh_token"),
    ]:
        if os.environ.get(env_k):
            cfg[cfg_k] = os.environ[env_k].strip()
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def refresh_access_token():
    cfg = load_config()
    rt = cfg.get("refresh_token", "").strip()
    cid = cfg.get("client_id", "").strip()
    csec = cfg.get("client_secret", "").strip()
    if not (rt and cid and csec):
        return None
    params = urllib.parse.urlencode({
        "refresh_token": rt,
        "client_id": cid,
        "client_secret": csec,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(ZOHO_TOKEN_URL, data=params, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    if "access_token" in tok:
        cfg["access_token"] = tok["access_token"]
        save_config(cfg)
        return tok["access_token"]
    return None


def zoho_request(method, endpoint, payload=None, _retried=False):
    cfg = load_config()
    token = cfg.get("access_token", "").strip()
    org_id = cfg.get("organization_id", DEFAULT_ORG_ID).strip()
    if not token:
        return {"ok": False, "error": "Zoho OAuth access_token not configured yet."}
    sep = "&" if "?" in endpoint else "?"
    url = f"{ZOHO_BASE}{endpoint}{sep}organization_id={org_id}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Zoho-oauthtoken {token}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return {"ok": True, "data": json.loads(resp.read().decode("utf-8"))}
    except urllib.error.HTTPError as e:
        if e.code == 401 and not _retried:
            new_tok = refresh_access_token()
            if new_tok:
                return zoho_request(method, endpoint, payload, _retried=True)
        return {"ok": False, "error": f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def fetch_zoho_items():
    return zoho_request("GET", "/items?per_page=200")


def push_order_to_zoho(order):
    """Creates an Invoice in Zoho Books for an online prepaid order."""
    line_items = [
        {
            "name": f"{it['name']} ({it['sku']})",
            "rate": it["price"],
            "quantity": it["qty"],
        }
        for it in order.get("items", [])
    ]
    payload = {
        "customer_name": order.get("customer_name", "Walk-in Customer"),
        "date": order.get("date"),
        "notes": f"Online Prepaid Order {order.get('order_id')} | Phone: {order.get('phone')} | Address: {order.get('address')} | UPI Ref: {order.get('upi_ref', 'Pending')}",
        "terms": "Prepaid orders only (No COD). No Return, No Exchange, and No Refund once sold.",
        "line_items": line_items,
    }
    return zoho_request("POST", "/invoices", payload)
