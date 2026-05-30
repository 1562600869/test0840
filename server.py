import http.server
import json
import sqlite3
import urllib.parse
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collectibles.db")
FRONTEND_DIR = os.path.dirname(os.path.abspath(__file__))
PORT = 3100
VALID_TYPES = {"avatar", "art", "game_item", "virtual_land", "other"}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS collectibles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            series TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('avatar','art','game_item','virtual_land','other')),
            acquisition_price INTEGER NOT NULL,
            acquisition_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'holding' CHECK(status IN ('holding','sold'))
        );
        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collectible_id INTEGER NOT NULL,
            sale_price INTEGER NOT NULL,
            sale_date TEXT NOT NULL,
            FOREIGN KEY (collectible_id) REFERENCES collectibles(id)
        );
    """)
    conn.commit()
    conn.close()

def parse_body(body_bytes):
    return json.loads(body_bytes.decode("utf-8"))

def json_response(code, data):
    payload = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    return code, {"Content-Type": "application/json; charset=utf-8"}, payload

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, code, headers, body):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path == "/" or path == "/index.html":
            self._serve_file("index.html", "text/html; charset=utf-8")
            return

        conn = get_db()
        try:
            if path == "/api/collectibles":
                rows = conn.execute("SELECT * FROM collectibles ORDER BY id DESC").fetchall()
                self.send(*json_response(200, [dict(r) for r in rows]))

            elif path == "/api/collectibles/by-series":
                rows = conn.execute(
                    "SELECT series, COUNT(*) as count, SUM(acquisition_price) as total_value "
                    "FROM collectibles GROUP BY series ORDER BY series"
                ).fetchall()
                self.send(*json_response(200, [dict(r) for r in rows]))

            elif path == "/api/stats/holdings":
                row = conn.execute(
                    "SELECT COUNT(*) as count, COALESCE(SUM(acquisition_price),0) as total_value "
                    "FROM collectibles WHERE status='holding'"
                ).fetchone()
                self.send(*json_response(200, dict(row)))

            elif path == "/api/stats/pnl":
                row = conn.execute(
                    "SELECT COALESCE(SUM(s.sale_price - c.acquisition_price),0) as total_pnl, "
                    "COUNT(*) as sold_count "
                    "FROM sales s JOIN collectibles c ON s.collectible_id = c.id"
                ).fetchone()
                self.send(*json_response(200, dict(row)))

            elif path.startswith("/api/sales/"):
                cid = path.split("/")[-1]
                rows = conn.execute(
                    "SELECT s.* FROM sales s WHERE s.collectible_id=?", (cid,)
                ).fetchall()
                self.send(*json_response(200, [dict(r) for r in rows]))

            else:
                self.send(*json_response(404, {"error": "not found"}))
        finally:
            conn.close()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""

        conn = get_db()
        try:
            if path == "/api/collectibles":
                d = parse_body(body)
                if d["type"] not in VALID_TYPES:
                    self.send(*json_response(400, {"error": "类型无效，只能是：头像、艺术、游戏道具、虚拟土地、其他"}))
                    return
                cur = conn.execute(
                    "INSERT INTO collectibles (name,series,type,acquisition_price,acquisition_date) "
                    "VALUES (?,?,?,?,?)",
                    (d["name"], d["series"], d["type"], d["acquisition_price"], d["acquisition_date"]),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM collectibles WHERE id=?", (cur.lastrowid,)).fetchone()
                self.send(*json_response(201, dict(row)))

            elif path.startswith("/api/collectibles/") and path.endswith("/sell"):
                cid = int(path.split("/")[-2])
                d = parse_body(body)
                item = conn.execute("SELECT * FROM collectibles WHERE id=?", (cid,)).fetchone()
                if not item:
                    self.send(*json_response(404, {"error": "藏品不存在"}))
                    return
                if item["status"] == "sold":
                    self.send(*json_response(400, {"error": "该藏品已出售，无法重复出售"}))
                    return
                sale_price = d["sale_price"]
                if not isinstance(sale_price, int) or sale_price <= 0:
                    self.send(*json_response(400, {"error": "出售价格必须是正整数（单位：分）"}))
                    return
                if d["sale_date"] < item["acquisition_date"]:
                    self.send(*json_response(400, {"error": "出售日期必须晚于或等于获取日期"}))
                    return
                conn.execute(
                    "INSERT INTO sales (collectible_id, sale_price, sale_date) VALUES (?,?,?)",
                    (cid, d["sale_price"], d["sale_date"]),
                )
                conn.execute("UPDATE collectibles SET status='sold' WHERE id=?", (cid,))
                conn.commit()
                sale = conn.execute("SELECT * FROM sales WHERE collectible_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
                self.send(*json_response(201, dict(sale)))

            else:
                self.send(*json_response(404, {"error": "not found"}))
        finally:
            conn.close()

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        conn = get_db()
        try:
            if path.startswith("/api/collectibles/"):
                cid = int(path.split("/")[-1])
                conn.execute("DELETE FROM sales WHERE collectible_id=?", (cid,))
                conn.execute("DELETE FROM collectibles WHERE id=?", (cid,))
                conn.commit()
                self.send(*json_response(200, {"ok": True}))
            else:
                self.send(*json_response(404, {"error": "not found"}))
        finally:
            conn.close()

    def _serve_file(self, filename, content_type):
        filepath = os.path.join(FRONTEND_DIR, filename)
        try:
            with open(filepath, "rb") as f:
                body = f.read()
            self.send(200, {"Content-Type": content_type}, body)
        except FileNotFoundError:
            self.send(*json_response(404, {"error": "file not found"}))

def main():
    init_db()
    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"数字藏品管理工具已启动 → http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
        server.server_close()

if __name__ == "__main__":
    main()
