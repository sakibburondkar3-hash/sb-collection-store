"""Lightweight HTTP server for SB Collection online store + Zoho Books sync."""
import datetime
import json
import mimetypes
import os
import re
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import zoho_sync

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
STATIC_DIR = os.path.join(ROOT, "static")
PRODUCTS_FILE = os.path.join(DATA_DIR, "products.json")
ORDERS_FILE = os.path.join(DATA_DIR, "orders.json")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def read_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class StoreHandler(SimpleHTTPRequestHandler):
    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body_json(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/products":
            return self._send_json(200, read_json(PRODUCTS_FILE, []))

        if path == "/api/orders":
            return self._send_json(200, read_json(ORDERS_FILE, []))

        if path == "/api/zoho/status":
            cfg = zoho_sync.load_config()
            return self._send_json(200, {
                "organization_id": cfg.get("organization_id", zoho_sync.DEFAULT_ORG_ID),
                "connected": bool(cfg.get("access_token")),
            })

        if path.startswith("/uploads/"):
            rel = os.path.basename(path)
            fpath = os.path.join(UPLOAD_DIR, rel)
            if os.path.isfile(fpath):
                ctype, _ = mimetypes.guess_type(fpath)
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            return self._send_json(404, {"error": "File not found"})

        # Serve static/index.html
        if path in ("/", "/index.html"):
            fpath = os.path.join(STATIC_DIR, "index.html")
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        return self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/products/update":
            body = self._read_body_json()
            sku = body.get("sku")
            products = read_json(PRODUCTS_FILE, [])
            for p in products:
                if p["sku"] == sku:
                    if "price" in body:
                        p["price"] = float(body["price"])
                    if "stock" in body:
                        p["stock"] = int(body["stock"])
                    if "name" in body:
                        p["name"] = str(body["name"])
                    write_json(PRODUCTS_FILE, products)
                    return self._send_json(200, {"ok": True, "product": p})
            return self._send_json(404, {"error": "Product not found"})

        if path == "/api/upload":
            # Raw binary upload with query/headers: X-SKU, X-Filename
            sku = self.headers.get("X-SKU", "").strip()
            orig_name = os.path.basename(self.headers.get("X-Filename", "media.bin"))
            ext = os.path.splitext(orig_name)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".webm"):
                return self._send_json(400, {"error": "Unsupported file type"})
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > 50 * 1024 * 1024:
                return self._send_json(400, {"error": "Invalid file size"})
            raw = self.rfile.read(length)
            safe_sku = re.sub(r"[^A-Za-z0-9_-]", "", sku) or "item"
            fname = f"{safe_sku}_{uuid.uuid4().hex[:8]}{ext}"
            with open(os.path.join(UPLOAD_DIR, fname), "wb") as f:
                f.write(raw)
            kind = "video" if ext in (".mp4", ".mov", ".webm") else "image"
            media_obj = {"url": f"/uploads/{fname}", "type": kind, "name": orig_name}
            products = read_json(PRODUCTS_FILE, [])
            for p in products:
                if p["sku"] == sku:
                    p.setdefault("media", []).append(media_obj)
                    write_json(PRODUCTS_FILE, products)
                    return self._send_json(200, {"ok": True, "media": media_obj, "product": p})
            return self._send_json(404, {"error": "SKU not found"})

        if path == "/api/orders":
            body = self._read_body_json()
            items = body.get("items", [])
            if not items:
                return self._send_json(400, {"error": "Cart is empty"})
            products = read_json(PRODUCTS_FILE, [])
            prod_map = {p["sku"]: p for p in products}
            total = 0.0
            for it in items:
                p = prod_map.get(it["sku"])
                if p:
                    qty = int(it.get("qty", 1))
                    p["stock"] = max(0, int(p.get("stock", 0)) - qty)
                    total += float(p["price"]) * qty
            write_json(PRODUCTS_FILE, products)

            orders = read_json(ORDERS_FILE, [])
            order_id = f"SB-ORD-{len(orders) + 1:04d}"
            order = {
                "order_id": order_id,
                "date": datetime.date.today().isoformat(),
                "customer_name": body.get("customer_name", ""),
                "phone": body.get("phone", ""),
                "address": body.get("address", ""),
                "upi_ref": body.get("upi_ref", ""),
                "items": items,
                "total": round(total, 2),
                "payment_mode": "Prepaid Only (No COD)",
                "policy": "No Return / No Exchange",
            }
            zoho_res = zoho_sync.push_order_to_zoho(order)
            order["zoho_sync"] = zoho_res
            orders.append(order)
            write_json(ORDERS_FILE, orders)
            return self._send_json(200, {"ok": True, "order": order})

        if path == "/api/zoho/config":
            body = self._read_body_json()
            cfg = {
                "organization_id": body.get("organization_id", zoho_sync.DEFAULT_ORG_ID).strip(),
                "access_token": body.get("access_token", "").strip(),
            }
            zoho_sync.save_config(cfg)
            return self._send_json(200, {"ok": True, "connected": bool(cfg["access_token"])})

        if path == "/api/zoho/sync":
            res = zoho_sync.fetch_zoho_items()
            if not res.get("ok"):
                return self._send_json(400, res)
            z_items = res["data"].get("items", [])
            products = read_json(PRODUCTS_FILE, [])
            by_sku = {p["sku"]: p for p in products}
            updated = 0
            for zi in z_items:
                sku = zi.get("sku")
                if sku and sku in by_sku:
                    by_sku[sku]["price"] = float(zi.get("rate", by_sku[sku]["price"]))
                    if "stock_on_hand" in zi:
                        by_sku[sku]["stock"] = int(float(zi["stock_on_hand"]))
                    updated += 1
            write_json(PRODUCTS_FILE, products)
            return self._send_json(200, {"ok": True, "updated": updated, "zoho_total": len(z_items)})

        return self._send_json(404, {"error": "Not found"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8765))
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    srv = ThreadingHTTPServer((host, port), StoreHandler)
    print(f"SB Collection Store running at http://{host}:{port}")
    srv.serve_forever()
