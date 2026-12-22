"""Cầu nối dịch qua Muse (muse.ai) — cho bước dịch của skill long-tieng (Second Brain), dùng chung mọi kênh.

Muse không có API. Script mở trang chat Muse bằng engine + hồ sơ đã đăng nhập của app này (data/muse_profiles/<id>),
không cần đăng nhập lại, không mở Chrome, không cần app đang mở:
  mở chat mới → đính file việc (.txt) → gửi tin hướng dẫn → chờ Muse trả thẻ file kết quả → mở trình xem → đọc chữ.

Chạy bằng .venv của app (có PySide6):
  .venv/Scripts/python.exe dev_scripts/muse_dich.py chay --job <job.txt> --schema <s.json>
        --ra <kq.json> [--nhan dich_c1] [--tai-khoan <id>] [--han 900] [--cho-tai-khoan 1800]
  .venv/Scripts/python.exe dev_scripts/muse_dich.py ds        # danh sách tài khoản + tài khoản đang bận

Mỗi lời gọi giữ RIÊNG một tài khoản (khoá file data/live/muse_dich/<id>.lock) — hai tiến trình không bao giờ mở chung
một hồ sơ; tài khoản app suite đang dùng (lane đang bật) cũng bỏ qua. Hết tài khoản rảnh → chờ tới --cho-tai-khoan.
Thoát 0 = xong (kq.json là JSON đúng schema) · 2 = Muse lỗi / quá hạn · 3 = tài khoản chưa đăng nhập · 4 = không có tài khoản rảnh.
"""
from __future__ import annotations

import argparse, base64, json, os, re, subprocess, sys, time, uuid
from pathlib import Path

SUITE = Path(__file__).resolve().parents[1]
DATA = SUITE / "data"
KHOA = DATA / "live" / "muse_dich"
sys.path.insert(0, str(SUITE))

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

NEW_CHAT = "https://muse.ai/thread/new"
TOKEN_TOI_THIEU = 3          # % token dự phòng tối thiểu để nhận việc (hạn mức tuần thường đã 100%)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------------ tài khoản
def tai_khoan():
    d = json.loads((DATA / "muse_accounts.json").read_text(encoding="utf-8"))
    acc = d if isinstance(d, list) else d.get("accounts", [])
    return [a for a in acc if isinstance(a, dict) and a.get("id") and a.get("profile")]


def dang_dung_boi_suite():
    """Tài khoản các lane đang bật của app suite đang mở (để không mở chung hồ sơ)."""
    p = subprocess.run([sys.executable, str(SUITE / "dev_scripts" / "ctl.py"), "status"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    if p.returncode != 0:
        return set()
    try:
        st = json.loads(p.stdout)
    except ValueError:
        return set()
    return {str((l.get("account") or {}).get("id")) for l in st.get("muse", {}).get("lanes", []) if l.get("in_mode")}


def _pid_song(pid):
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259
    except Exception:
        return True


def _khoa_ban(id_):
    f = KHOA / f"{id_}.lock"
    if not f.is_file():
        return False
    try:
        pid = int(f.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return False
    if _pid_song(pid):
        return True
    f.unlink(missing_ok=True)
    return False


def giu_tai_khoan(chon, cho, bo=()):
    """Giữ một tài khoản rảnh (token dự phòng nhiều nhất). Trả dict tài khoản hoặc None."""
    KHOA.mkdir(parents=True, exist_ok=True)
    het = time.time() + cho
    bao = 0
    while True:
        suite = dang_dung_boi_suite()
        # free_percent / tokens_percent = phần ĐÃ DÙNG (account_store.apply_usage). Còn hạn mức tuần đi trước,
        # rồi tới tài khoản dùng ít token dự phòng nhất.
        def con(a):
            return int(a.get("free_percent") or 0) < 100 or int(a.get("tokens_percent") or 0) <= 100 - TOKEN_TOI_THIEU
        # region_blocked / video_limit_until chỉ chặn TẠO VIDEO — dịch chữ vẫn được (chủ kênh 2026-12-13): không lọc theo hai cờ đó.
        ung = [a for a in tai_khoan() if not a.get("cookie_invalid") and a["id"] not in suite and a["id"] not in bo
               and (chon == a["id"] or (not chon and con(a)))]
        ung.sort(key=lambda a: (int(a.get("free_percent") or 0) >= 100, int(a.get("tokens_percent") or 0)))
        for a in ung:
            if _khoa_ban(a["id"]):
                continue
            f = KHOA / f"{a['id']}.lock"
            try:
                fd = os.open(str(f), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                continue
            os.write(fd, f"{os.getpid()} {time.time():.0f}".encode()); os.close(fd)
            return a
        if time.time() > het:
            return None
        if time.time() - bao > 60:
            log("chờ tài khoản Muse rảnh…"); bao = time.time()
        time.sleep(5)


def tra_tai_khoan(a):
    (KHOA / f"{a['id']}.lock").unlink(missing_ok=True)


# ------------------------------------------------------------------ trình duyệt (QtWebEngine, đồng bộ hoá bằng QEventLoop)
class Trang:
    def __init__(self, acc):
        from PySide6.QtCore import QEventLoop, QTimer, QUrl, Qt
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication
        from infrastructure.browser.identity import apply_chrome_identity
        self.QEventLoop, self.QTimer, self.QUrl = QEventLoop, QTimer, QUrl
        self.app = QApplication.instance() or QApplication(sys.argv[:1])
        path = DATA / acc["profile"]
        self.profile = QWebEngineProfile(f"FootageFinderMuse_{acc['id']}", self.app)
        self.profile.setPersistentStoragePath(str(path))
        self.profile.setCachePath(str(path / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        apply_chrome_identity(self.profile)
        self.page = QWebEnginePage(self.profile, self.app)
        self.view = QWebEngineView()
        self.view.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.view.setPage(self.page)
        self.view.resize(1400, 900)
        self.view.move(-10000, -10000)        # Muse chỉ chạy khi trang "visible": hiện cửa sổ ngoài màn hình
        self.view.show()

    def ngu(self, s):
        loop = self.QEventLoop()
        self.QTimer.singleShot(int(s * 1000), loop.quit)
        loop.exec()

    def js(self, code, han=30):
        loop, kq = self.QEventLoop(), {}

        def xong(r):
            kq["v"] = r
            loop.quit()
        self.page.runJavaScript(code, 0, xong)
        self.QTimer.singleShot(int(han * 1000), loop.quit)
        loop.exec()
        v = kq.get("v")
        if isinstance(v, str):
            try:
                return json.loads(v)
            except ValueError:
                return v
        return v

    def mo(self, url):
        self.page.load(self.QUrl(url))

    def dong(self):
        try:
            self.view.close()
            self.page.deleteLater()
            self.ngu(0.5)
        except Exception:
            pass


# JS riêng của cầu nối: lượt trả lời của tin người dùng mang khoá, thẻ file trong đó, trình xem file.
_JS_CHUNG = r"""
const clean = (v) => String(v || "").replace(/\s+/g, " ").trim();
const msgs = () => [...document.querySelectorAll('[data-message-item="true"]')];
const anchorOf = (key) => msgs().filter((m) => m.dataset.messageRole === "user" && m.textContent.includes(key)).pop();
const replyOf = (a) => { const all = msgs(), out = []; for (let i = all.indexOf(a) + 1; i < all.length; i++) {
  if (all[i].dataset.messageRole === "user") break; out.push(all[i]); } return out; };
const cards = (rs) => rs.flatMap((m) => [...m.querySelectorAll('[data-testid^="hatch-chat-file-card"]')]);
const label = (c) => { const t = c.querySelector('[title]'); return clean(t ? t.getAttribute('title') : c.textContent); };
"""


def js_tra_loi(key):
    return "(() => {" + _JS_CHUNG + f"const key = {json.dumps(key)};" + r"""
const a = anchorOf(key);
if (!a) return JSON.stringify({ found: false });
const rs = replyOf(a);
const busy = Boolean(document.querySelector('[data-testid="hatch-chat-typing-indicator"]'));
return JSON.stringify({ found: true, busy, n: rs.length, files: cards(rs).map(label),
  text: clean(rs.map((m) => m.textContent).join(" ")).slice(-600) });
})()"""


def js_mo_the(key, ten):
    return "(() => {" + _JS_CHUNG + f"const key = {json.dumps(key)}, ten = {json.dumps(ten)};" + r"""
const a = anchorOf(key); if (!a) return JSON.stringify({ ok: false, why: "no_anchor" });
const c = cards(replyOf(a)).filter((x) => label(x) === ten).pop();
if (!c) return JSON.stringify({ ok: false, why: "no_card" });
c.scrollIntoView({ block: "center" }); c.click();
return JSON.stringify({ ok: true });
})()"""


# Đọc chữ trong trình xem: phần tử có chữ dài nhất mà parse được JSON. Chưa parse được → bật "View source".
JS_DOC_XEM = r"""(() => {
const cand = [...document.querySelectorAll("pre, code, textarea, [class*='source'], [class*='code'], [contenteditable]")]
  .map((e) => e.value !== undefined && e.tagName === "TEXTAREA" ? e.value : e.innerText || "")
  .map((t) => t.trim()).filter((t) => /^[\[{]/.test(t)).sort((a, b) => b.length - a.length);
for (const t of cand) { try { JSON.parse(t); return JSON.stringify({ ok: true, text: t }); } catch (e) {} }
return JSON.stringify({ ok: false, n: cand.length });
})()"""

JS_BAT_NGUON = r"""(() => {
const lab = (b) => (b.getAttribute("aria-label") || b.textContent || "").trim();
const menu = [...document.querySelectorAll('[role="menuitemcheckbox"], [role="menuitem"]')]
  .find((m) => /view source|xem nguồn|mã nguồn|nguồn/i.test(lab(m)));
if (menu) { menu.click(); return JSON.stringify({ step: "source" }); }
const more = [...document.querySelectorAll("button")].filter((b) => /^(more actions|thao tác khác|hành động khác|thêm thao tác)$/i.test(lab(b))).pop();
if (more) { more.click(); return JSON.stringify({ step: "menu" }); }
return JSON.stringify({ step: "none" });
})()"""

JS_DONG_XEM = r"""(() => {
const b = [...document.querySelectorAll("button")].filter((x) => /^(close|đóng)$/i.test((x.getAttribute("aria-label") || "").trim())).pop();
if (b) b.click(); return "ok"; })()"""


def tin_nhan(ten_file, ten_kq, schema, key):
    return (f"[{key}] Đọc file đính kèm {ten_file}: đó là một việc dịch lời lồng tiếng. Làm đúng mọi yêu cầu trong file, "
            f"riêng câu cấm dùng công cụ thì bỏ qua — ở đây bạn được chạy code để kiểm tra. "
            f"Ghi kết quả ra MỘT file tên {ten_kq}, nội dung là JSON đúng JSON Schema sau: {json.dumps(schema, ensure_ascii=False)}. "
            f"Chạy code kiểm tra file parse được và có đủ mọi id của dữ liệu, rồi gửi file đó. Không cần giải thích thêm.")


def chup(tr, a):
    """Lỗi / quá hạn: chụp trang Muse cạnh file kết quả (<ra>.loi.png) để biết ngay Muse đang hiện gì."""
    try:
        f = Path(a.ra).with_suffix(".loi.png")
        tr.view.grab().save(str(f))
        log("ảnh trang lúc lỗi:", f)
    except Exception as e:
        log("không chụp được trang:", e)


def chay(a):
    """Tài khoản hiện "chưa đăng nhập" (cookie hết hạn, hoặc app suite đang giữ hồ sơ đó — thử 2026-12-13) → bỏ qua, lấy
    tài khoản rảnh khác; chỉ thoát 3 khi mọi tài khoản còn lại đều chưa đăng nhập."""
    # --bo: tài khoản vừa lỗi ở lần thử trước (1207_cfk: 3 lần liền rơi vào cùng Muse 5 "Không xác nhận là đã gửi")
    bo = {x for x in (a.bo or "").split(",") if x}
    while True:
        acc = giu_tai_khoan(a.tai_khoan, a.cho_tai_khoan, bo)
        if not acc:
            log("KHONG CO TAI KHOAN RANH" if not bo else f"MOI TAI KHOAN CON LAI CHUA DANG NHAP ({len(bo)} đã thử)")
            return 3 if bo else 4
        ma = _chay_mot(a, acc)
        if ma == 3 and not a.tai_khoan:
            bo.add(acc["id"]); continue
        return ma


def _chay_mot(a, acc):
    from providers.muse import dom_scripts as D
    job = Path(a.job)
    schema = json.loads(Path(a.schema).read_text(encoding="utf-8"))
    nhan = re.sub(r"[^A-Za-z0-9_]", "_", a.nhan or job.stem)[:40]
    key = f"LT-{nhan}-{uuid.uuid4().hex[:6]}"
    ten_file, ten_kq = f"{nhan}.txt", f"ket_qua_{nhan}.txt"      # .txt: trình xem hiện chữ thô, không cây JSON
    log(f"tài khoản {acc['name']} ({acc['id']}, token {acc.get('tokens_percent')}%) · việc {nhan}")
    tr = None
    try:
        tr = Trang(acc)
        tr.mo(NEW_CHAT)
        het = time.time() + 90
        while True:
            tr.ngu(1.5)
            st = tr.js(D.STATE_JS)
            d = (st or {}).get("data") or {} if isinstance(st, dict) else {}
            if d.get("logged_in") and "/thread/new" in str(d.get("url")):
                break
            if d.get("not_logged_in"):
                log("CHUA DANG NHAP", acc["name"]); return 3
            if time.time() > het:
                log("không mở được chat Muse:", d); return 2
        # đính file việc
        noi_dung = job.read_bytes()
        r = tr.js(D.attach_js([dict(name=ten_file, mime="text/plain", b64=base64.b64encode(noi_dung).decode())]), 60)
        if not (isinstance(r, dict) and r.get("ok")):
            log("đính file lỗi:", r); return 2
        t_dinh = time.time()
        het = t_dinh + 60
        while True:
            tr.ngu(1.5)
            s = tr.js(D.ATTACH_STATE_JS)
            dd = (s or {}).get("data") or {} if isinstance(s, dict) else {}
            if not dd.get("busy") and (nhan in str(dd.get("html", "")) or time.time() - t_dinh > 8):
                break
            if time.time() > het:
                log("file đính kèm không hiện trong ô nhập"); return 2
        tr.ngu(1.5)
        # gửi tin
        msg = tin_nhan(ten_file, ten_kq, schema, key)
        # Bấm Gửi "ok" chưa chắc tin đã đi (thử PRI 2026-12-13: chờ suông 18 phút, tin không lên chat) → chỉ coi là đã gửi
        # khi tin mang khoá hiện trong chat; không thấy sau 25 s thì gõ + gửi lại.
        da_gui, r = False, None
        for lan in range(8):
            tr.js(D.fill_js(msg)); tr.ngu(0.8)
            r = tr.js(D.submit_js(msg))
            if not (isinstance(r, dict) and r.get("ok")):
                tr.ngu(2); continue
            het_gui = time.time() + 25
            while time.time() < het_gui:
                tr.ngu(1.5)
                if (tr.js(js_tra_loi(key)) or {}).get("found"):
                    da_gui = True; break
            if da_gui:
                break
            log(f"bấm Gửi nhưng tin chưa lên chat (lần {lan + 1}) — gửi lại")
        if not da_gui:
            log("không gửi được tin:", r); chup(tr, a); return 2
        t0 = time.time()
        log("đã gửi, chờ Muse…")
        # chờ thẻ file kết quả, Muse hết bận
        het, on_dinh, cuoi = t0 + a.han, 0, None
        while True:
            tr.ngu(3)
            r = tr.js(js_tra_loi(key)) or {}
            co = ten_kq in (r.get("files") or [])
            if co and not r.get("busy"):
                on_dinh += 1
                if on_dinh >= 2:
                    break
            else:
                on_dinh = 0
            if r.get("text") != cuoi and r.get("text"):
                cuoi = r.get("text")
            if time.time() > het:
                log(f"quá {a.han}s chưa có {ten_kq}; Muse nói: {cuoi or '-'}"); chup(tr, a); return 2
            if not r.get("busy") and r.get("n") and not co and time.time() - t0 > 60:
                # Muse trả lời xong mà không có file đúng tên → nhắc một lần
                if not getattr(a, "_da_nhac", False):
                    a._da_nhac = True
                    nhac = f"[{key}] Chưa thấy file {ten_kq}. Hãy ghi kết quả ra đúng file {ten_kq} rồi gửi file đó."
                    tr.js(D.fill_js(nhac)); tr.ngu(0.8); tr.js(D.submit_js(nhac))
                    log("Muse trả lời không kèm file — nhắc lại:", (cuoi or "")[-200:])
        log(f"Muse xong sau {time.time() - t0:.0f}s, đọc {ten_kq}")
        # đọc file
        tr.js(js_mo_the(key, ten_kq)); tr.ngu(2.5)
        text = None
        for lan in range(8):
            r = tr.js(JS_DOC_XEM) or {}
            if r.get("ok"):
                text = r["text"]; break
            tr.js(JS_BAT_NGUON); tr.ngu(1.5)
        tr.js(JS_DONG_XEM)
        if text is None:
            log("không đọc được nội dung file trong trình xem"); return 2
        Path(a.ra).write_text(text, encoding="utf-8")
        log(f"XONG {nhan} · {len(text)} ký tự · {time.time() - t0:.0f}s · tài khoản {acc['name']}")
        return 0
    finally:
        if tr:
            tr.dong()
        tra_tai_khoan(acc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lenh", choices=["chay", "ds"])
    ap.add_argument("--job"); ap.add_argument("--schema"); ap.add_argument("--ra"); ap.add_argument("--nhan", default="")
    ap.add_argument("--tai-khoan", default="")
    ap.add_argument("--bo", default="", help="id tài khoản bỏ qua, ngăn bằng dấu phẩy")
    ap.add_argument("--han", type=int, default=900)
    ap.add_argument("--cho-tai-khoan", type=int, default=1800)
    a = ap.parse_args()
    if a.lenh == "ds":
        suite = dang_dung_boi_suite()
        for x in tai_khoan():
            tt = "suite đang dùng" if x["id"] in suite else ("đang dịch" if _khoa_ban(x["id"]) else "rảnh")
            print(f"{x['id']}  {x['name']:<38} token {x.get('tokens_percent')}%  tuần {x.get('free_percent')}%  "
                  f"{'COOKIE HỎNG ' if x.get('cookie_invalid') else ''}{tt}")
        return 0
    if not (a.job and a.schema and a.ra):
        ap.error("chay cần --job --schema --ra")
    return chay(a)


if __name__ == "__main__":
    sys.exit(main())
