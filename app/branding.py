"""Chạy nền việc đổi tên + ảnh đại diện của một kênh trên các nền tảng (TikTok, Facebook, YouTube)."""
import logging
import threading
import time
import traceback

from playwright.sync_api import sync_playwright

from . import db
from .browser import launch, prepare_profile, profile_key, profile_lock, worker_key
from .config import SHOTS_DIR
from .platforms import branding
from .platforms.base import UploadError

log = logging.getLogger("app.branding")
ORDER = ["tiktok", "facebook", "youtube"]
FUNCS = {"tiktok": branding.tiktok, "facebook": branding.facebook, "youtube": branding.youtube}
READ = {"tiktok": lambda page, acc: branding.tiktok_name(page),
        "youtube": lambda page, acc: branding.youtube_name(page),
        "facebook": lambda page, acc: branding.facebook_name(page, (acc.get("target_name") or "").strip())}
_status: dict[str, dict] = {}   # khoá profile của kênh -> tiến trình
_guard = threading.Lock()


def status() -> dict:
    return {s["group"]: s for s in _status.values()}


def group_renamed(old_names: set, new: str):
    """Kênh vừa đổi tên trong tool -> trạng thái đổi tên/ảnh gần nhất hiện dưới tên mới."""
    for st in _status.values():
        if st["group"] in old_names and st["state"] != "running":
            st["group"] = new


def start(group: str, name: str, avatar: str, platforms: list[str], fb_password: str = "",
          rename=None, sync: bool = False, tiktok_id: str = "") -> dict:
    """fb_password: chỉ giữ trong bộ nhớ cho lần chạy này (Facebook đòi xác nhận khi đổi tên Trang), không ghi ra đâu.
    rename(old, new): nếu có -> đổi xong thì đổi luôn tên kênh trong tool (làm trên server, không phụ thuộc trình duyệt).
    sync=True: không đổi gì, chỉ đọc TÊN THẬT trên từng nền tảng rồi ghi vào tool."""
    gkey = profile_key({"id": 0, "browser_group": group})
    accs = {a["platform"]: a for a in db.rows("SELECT * FROM accounts WHERE browser_group<>''") if profile_key(a) == gkey}
    if not accs:   # trang web đang hiện tên kênh cũ (kênh vừa được đổi tên ở chỗ khác)
        raise UploadError(f'Không tìm thấy kênh "{group}" trong tool — có thể kênh vừa được đổi tên. '
                          "Danh sách đã được tải lại, hãy bấm lại nút ở kênh với tên mới.")
    todo = [p for p in ORDER if (sync or p in platforms) and p in accs]
    if not todo:
        raise UploadError("Kênh không có tài khoản TikTok / Facebook / YouTube nào được chọn")
    with _guard:
        cur = _status.get(gkey)
        if cur and cur["state"] == "running":
            raise UploadError("Kênh này đang đổi tên / ảnh, hãy chờ xong")
        st = _status[gkey] = {"group": group, "name": name, "avatar": bool(avatar), "tiktok_id": tiktok_id, "state": "running",
                              "mode": "sync" if sync else "brand", "started": db.now(), "finished": None,
                              "steps": {p: {"state": "waiting", "msg": "Đang chờ…"} for p in todo}}
    threading.Thread(target=_run, args=(st, [accs[p] for p in todo], name, avatar, fb_password, rename, sync, tiktok_id),
                     daemon=True).start()
    return st


def _sync_one(page, acc, step):
    """Đọc tên thật trên nền tảng rồi ghi vào tool."""
    p = acc["platform"]
    step["msg"] = "Đang đọc tên…"
    real = READ[p](page, acc).strip()
    step["name"] = real
    if p == "facebook" and (acc.get("target_name") or "").strip():
        # Trang đã được duyệt tên mới -> cập nhật luôn tên Trang dùng để chuyển sang Trang khi đăng video
        db.execute("UPDATE accounts SET name=?, target_name=? WHERE id=?", (real, real, acc["id"]))
    else:
        db.execute("UPDATE accounts SET name=? WHERE id=?", (real, acc["id"]))
    old = acc["name"]
    step.update(state="done", msg=f"Tên thật: {real}" + (f" (trong tool trước là {old})" if old != real else " — khớp"))


def _run(st, accs, name, avatar, fb_password="", rename=None, sync=False, tiktok_id=""):
    headless = db.get_setting("headless", "0") == "1"
    for acc in accs:
        p = acc["platform"]
        step = st["steps"][p]
        step.update(state="running", msg="Đang mở Chrome…")
        key = worker_key(acc, p)
        lock = profile_lock(key)
        if not lock.acquire(timeout=600):   # chờ tối đa 10 phút nếu đang có bài đăng dở
            step.update(state="failed", msg="Chrome của tài khoản này đang bận (đang đăng bài / đang mở). Thử lại sau.")
            continue
        try:
            if not prepare_profile(key):
                raise UploadError("Cửa sổ Chrome gốc của kênh đang mở — hãy đóng lại rồi thử lại")
            with sync_playwright() as pw:
                try:   # đổi tên Facebook có thể đòi người dùng nhập mật khẩu -> luôn hiện cửa sổ
                    ctx = launch(pw, key, headless=headless and (sync or p != "facebook"))
                except Exception as e:
                    raise UploadError("Không mở được Chrome của kênh (cửa sổ Chrome của kênh đang mở?). "
                                      "Hãy đóng lại rồi thử lại.") from e
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.set_default_timeout(60_000)
                try:
                    if sync:
                        _sync_one(page, acc, step)
                    else:
                        step["msg"] = "Đang đổi…"
                        if p == "facebook":
                            done = FUNCS[p](page, name, avatar, (acc.get("target_name") or "").strip(),
                                            notify=lambda m, s=step: s.update(msg=m, state="input"), password=fb_password)
                        elif p == "tiktok":
                            done = FUNCS[p](page, name, avatar, tiktok_id=tiktok_id)
                        else:
                            done = FUNCS[p](page, name, avatar)
                        step.update(state="done", msg="Đã đổi: " + ", ".join(done))
                        if name and p != "facebook":   # Facebook còn chờ duyệt tên -> giữ tên cũ tới khi được duyệt
                            db.execute("UPDATE accounts SET name=? WHERE id=?", (name, acc["id"]))
                except Exception:
                    shot = f"brand_{p}_{int(time.time())}.png"
                    try:
                        page.screenshot(path=str(SHOTS_DIR / shot))
                        step["shot"] = shot
                    except Exception:
                        pass
                    raise
                finally:
                    ctx.close()
        except Exception as e:
            msg = str(e) if isinstance(e, UploadError) else f"{type(e).__name__}: {e}"
            step.update(state="failed", msg=msg[:500])
            log.error("Đổi tên/ảnh %s (%s) lỗi: %s\n%s", st["group"], p, msg, traceback.format_exc())
        finally:
            lock.release()
    if rename and name and name != st["group"] and any(s["state"] == "done" for s in st["steps"].values()):
        try:
            rename(st["group"], name)
            st["renamed"] = {"from": st["group"], "to": name}
            st["group"] = name   # trạng thái hiện dưới tên kênh mới
        except Exception as e:
            st["rename_err"] = str(getattr(e, "detail", "") or e)
            log.error("Đổi tên kênh trong tool %s -> %s lỗi: %s", st["group"], name, st["rename_err"])
    st["state"] = "failed" if any(s["state"] == "failed" for s in st["steps"].values()) else "done"
    st["finished"] = db.now()
    log.info("Đổi tên/ảnh kênh %s xong: %s", st["group"], {p: s["state"] for p, s in st["steps"].items()})
