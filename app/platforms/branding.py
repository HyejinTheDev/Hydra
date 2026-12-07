"""Đổi TÊN và ẢNH ĐẠI DIỆN của kênh ngay trên nền tảng (TikTok, Trang Facebook, kênh YouTube).

Mỗi hàm nhận `page` (Chrome đã đăng nhập kênh), `name` (tên mới, rỗng = giữ), `avatar` (đường dẫn ảnh, rỗng = giữ)
và trả về danh sách câu mô tả những gì đã làm. Gặp giới hạn của nền tảng thì báo lỗi rõ ràng (UploadError).
"""
import json
import re
from pathlib import Path

from .base import NotLoggedIn, UploadError, rx, try_click


def small_avatar(path: str) -> str:
    """Ảnh vuông tối đa 1024px, PNG < ~2 MB — YouTube giới hạn 4 MB, TikTok cũng hay từ chối ảnh quá nặng.
    Ảnh không vuông thì cắt giữa thành hình vuông. Trả về đường dẫn ảnh đã thu nhỏ (cạnh file gốc)."""
    if not path:
        return path
    from PIL import Image
    src = Path(path)
    out = src.with_name(src.stem + "_1024.png")
    if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime:
        return str(out)
    im = Image.open(src).convert("RGB")
    s = min(im.size)
    left, top = (im.width - s) // 2, (im.height - s) // 2
    im = im.crop((left, top, left + s, top + s))
    if s > 1024:
        im = im.resize((1024, 1024), Image.LANCZOS)
    im.save(out, "PNG", optimize=True)
    return str(out)

# ---------------------------------------------------------------- TikTok
def _tiktok_username(page) -> str:
    page.goto("https://www.tiktok.com/passport/web/account/info/?aid=1459&app_language=vi-VN")
    try:
        username = (json.loads(page.inner_text("body")).get("data") or {}).get("username")
    except ValueError:
        username = None
    if not username:
        raise NotLoggedIn("TikTok")
    return username


def tiktok_name(page) -> str:
    """Tên hiển thị thật trên TikTok — tiêu đề trang hồ sơ là "Tên (@username) | TikTok"."""
    username = _tiktok_username(page)
    page.goto(f"https://www.tiktok.com/@{username}?lang=vi-VN", wait_until="domcontentloaded")
    try:
        page.wait_for_function("document.title.includes('(@')", timeout=30_000)
    except Exception:
        pass
    m = re.match(r"\s*(.+?)\s*\(@", page.title())
    if m:
        return m.group(1)
    sub = page.locator('[data-e2e="user-subtitle"]')
    if sub.count() and sub.first.inner_text().strip():
        return sub.first.inner_text().strip()
    raise UploadError(f"TikTok: không đọc được tên kênh (tiêu đề trang: {page.title()})")


TIKTOK_ID_RX = re.compile(r"^[A-Za-z0-9_.]{2,24}$")


def tiktok(page, name: str, avatar: str, tiktok_id: str = "") -> list[str]:
    """tiktok_id: TikTok ID (@username) mới — để trống = giữ nguyên. TikTok chỉ cho đổi ID 30 ngày một lần."""
    avatar = small_avatar(avatar)
    tiktok_id = tiktok_id.strip().lstrip("@")
    if tiktok_id and not TIKTOK_ID_RX.match(tiktok_id):
        raise UploadError("TikTok ID chỉ gồm chữ cái không dấu, chữ số, dấu gạch dưới và dấu chấm (2–24 ký tự)")
    username = _tiktok_username(page)
    page.goto(f"https://www.tiktok.com/@{username}?lang=vi-VN", wait_until="domcontentloaded")
    page.locator('[data-e2e="edit-profile-entrance"]').click(timeout=30_000)
    popup = page.locator('[data-e2e="edit-profile-popup"]')
    popup.wait_for(timeout=20_000)
    done = []
    if avatar:
        popup.locator("input[type=file]").first.set_input_files(avatar)
        # Bước "Chỉnh sửa ảnh" (cắt ảnh) -> nút Áp dụng (bản tiếng Việt ghi là "Đăng ký")
        page.get_by_role("button", name=rx("Apply", "Áp dụng", "Đăng ký")).last.click(timeout=30_000)
        page.wait_for_timeout(2500)
        done.append("ảnh đại diện")
    if name:
        box = popup.locator('[data-e2e="edit-profile-name-input"] input').first
        if box.input_value().strip() != name:
            if not box.is_enabled():
                raise UploadError("TikTok chỉ cho đổi tên 7 ngày một lần — hiện chưa đổi được tên")
            box.fill(name)
            done.append(f"tên → {name}")
    if tiktok_id and tiktok_id.lower() != username.lower():
        idbox = popup.locator('[data-e2e="edit-profile-username-input"] input').first
        if not idbox.is_enabled():
            raise UploadError("TikTok chỉ cho đổi TikTok ID 30 ngày một lần — hiện chưa đổi được ID")
        idbox.fill(tiktok_id)
        page.wait_for_timeout(3000)   # TikTok kiểm tra ID còn trống không
        tip = popup.locator('[data-e2e="edit-profile-username-tip"]')
        tip_txt = tip.first.inner_text().strip() if tip.count() else ""
        if re.search(r"không khả dụng|đã được sử dụng|not available|already|taken|không hợp lệ|invalid", tip_txt, re.I):
            raise UploadError(f"TikTok không nhận ID @{tiktok_id}: {tip_txt}")
        done.append(f"ID → @{tiktok_id}")
    if not done:
        return ["không có gì thay đổi"]
    save = popup.locator('[data-e2e="edit-profile-save"]')
    save.click(timeout=20_000)
    page.wait_for_timeout(2500)
    # TikTok có thể hỏi xác nhận đổi biệt danh
    try_click(page.get_by_role("button", name=rx("Confirm", "Xác nhận", "Lưu", "Save")), timeout=3000)
    try:
        popup.wait_for(state="hidden", timeout=30_000)
    except Exception:
        tip = popup.inner_text()[:300] if popup.count() else ""
        raise UploadError(f"TikTok chưa lưu được hồ sơ. {tip}".strip())
    if tiktok_id and tiktok_id.lower() != username.lower():
        page.wait_for_timeout(3000)
        now_id = _tiktok_username(page)
        if now_id.lower() != tiktok_id.lower():
            raise UploadError(f"TikTok: đã bấm Lưu nhưng ID vẫn là @{now_id}")
        username = now_id   # hồ sơ giờ nằm ở link mới
    if name:   # kiểm tra lại: tiêu đề trang hồ sơ là "Tên (@username) | TikTok"; TikTok hay trả trang cũ một lúc -> thử vài lần
        for i in range(4):
            page.wait_for_timeout(5000)
            page.goto(f"https://www.tiktok.com/@{username}?lang=vi-VN&_={i}", wait_until="domcontentloaded")
            try:
                page.wait_for_function("document.title.includes('(@')", timeout=20_000)
            except Exception:
                pass
            if name in page.title():
                break
        else:
            raise UploadError(f"TikTok: đã bấm Lưu nhưng tên vẫn chưa đổi (tiêu đề trang: {page.title()})")
    return done


# ---------------------------------------------------------------- Facebook (Trang)
FB_PENDING = re.compile(r"already made a request|đã tạo yêu cầu|đã gửi yêu cầu|đã có yêu cầu", re.I)
FB_PIC_ACTIONS = ('div[role=button][aria-label="Profile picture actions"], '
                  'div[role=button][aria-label*="ảnh đại diện" i]')


FB_NAME_BOX = "input[type=text]:not([role=combobox])"


def _fb_name_box(page):
    """Ô sửa tên Trang. Facebook mới: settings/?tab=profile mở thẳng mục Name (ô nhập có sẵn);
    cách cũ: tab additional_profile_info_category rồi bấm chữ "Name" (nay bị chuyển sang trang tìm kiếm)."""
    box = page.locator(FB_NAME_BOX).first
    page.goto("https://www.facebook.com/settings/?tab=profile", wait_until="domcontentloaded")
    try:
        box.wait_for(timeout=15_000)
        return box
    except Exception:
        pass
    page.goto("https://www.facebook.com/settings/?tab=additional_profile_info_category", wait_until="domcontentloaded")
    page.wait_for_timeout(5000)
    name_link = page.get_by_text(rx("Name", "Tên"), exact=True).first   # (nút "Username" cũng chứa chữ Name)
    if name_link.count():
        name_link.click(timeout=15_000)
        try:
            box.wait_for(timeout=15_000)
            return box
        except Exception:
            pass
    raise UploadError("Facebook không mở ô đổi tên Trang (trang cài đặt không có mục Name — có thể Trang vừa đổi tên, "
                      "60 ngày mới đổi lại được, hoặc giao diện Facebook đã đổi)")


def facebook(page, name: str, avatar: str, target_name: str = "", notify=None, password: str = "") -> list[str]:
    avatar = small_avatar(avatar)
    from .facebook import _active_page_id, switch_to_page
    page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if "login" in page.url or page.locator('input[name="email"]').count():
        raise NotLoggedIn("Facebook")
    if target_name and not _active_page_id(page):
        switch_to_page(page, target_name)   # đổi tên / ảnh của TRANG chứ không phải trang cá nhân
    done = []
    if avatar:
        page.goto("https://www.facebook.com/me", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        page.locator(FB_PIC_ACTIONS).first.click(timeout=30_000)
        page.locator("[role=menuitem]").filter(has_text=re.compile(r"Choose profile picture|Chọn ảnh đại diện", re.I)).first.click(timeout=15_000)
        dlg = page.locator("[role=dialog]").filter(has_text=re.compile(r"Choose profile picture|Chọn ảnh đại diện", re.I)).last
        dlg.locator("input[type=file]").first.set_input_files(avatar)
        save = dlg.get_by_role("button", name=rx("Save", "Lưu"))
        save.wait_for(timeout=60_000)
        page.wait_for_timeout(1500)
        save.click()
        dlg.wait_for(state="hidden", timeout=90_000)
        done.append("ảnh đại diện")
    if name:
        box = _fb_name_box(page)
        if box.input_value().strip() == name:
            done.append("tên đã đúng sẵn")
        else:
            if not box.is_editable():
                raise UploadError("Facebook chưa cho đổi tên Trang (chỉ đổi được 60 ngày một lần)")
            box.fill(name)
            page.wait_for_timeout(1500)
            if page.get_by_text(FB_PENDING).count():
                return done + ["tên: đã có yêu cầu đổi tên đang chờ Facebook duyệt (chưa gửi thêm được)"]
            page.get_by_role("button", name=rx("Review change", "Xem lại thay đổi", "Xem lại")).first.click(timeout=20_000)
            page.wait_for_timeout(3000)
            page.get_by_role("button", name=rx("Submit for approval", "Gửi đi phê duyệt", "Gửi để phê duyệt", "Gửi phê duyệt")).first.click(timeout=20_000)
            page.wait_for_timeout(4000)
            pw = page.locator("[role=dialog] input[type=password]")
            if pw.count() and pw.first.is_visible() and password:
                # Facebook đòi nhập lại mật khẩu: dùng mật khẩu người dùng vừa nhập cho lần này (không lưu ở đâu cả)
                pw.first.fill(password)
                page.get_by_role("button", name=rx("Confirm", "Xác nhận", "Tiếp tục", "Continue")).last.click(timeout=15_000)
                page.wait_for_timeout(5000)
                if pw.count() and pw.first.is_visible():
                    raise UploadError("Facebook báo sai mật khẩu (hoặc chưa nhận) — tên Trang chưa đổi")
            elif pw.count() and pw.first.is_visible():
                # Không có mật khẩu: tool KHÔNG lưu mật khẩu -> chờ người dùng tự nhập trong cửa sổ Chrome
                if notify:
                    notify("⚠ Facebook đòi nhập MẬT KHẨU để đổi tên — hãy nhập mật khẩu rồi bấm Confirm trong cửa sổ Chrome "
                           "vừa mở (tool chờ tối đa 5 phút)")
                try:
                    page.bring_to_front()
                    pw.first.focus()
                    pw.first.wait_for(state="hidden", timeout=300_000)
                except Exception:
                    raise UploadError("Facebook đòi nhập mật khẩu để đổi tên Trang nhưng chưa ai nhập (hết 5 phút) — tên chưa đổi")
                page.wait_for_timeout(4000)
            if page.get_by_text(FB_PENDING).count():   # Facebook quay về hộp Tên và báo đã có yêu cầu = vừa gửi xong
                return done + [f"tên → {name} (đã gửi, chờ Facebook duyệt)"]
            dlg = page.locator("[role=dialog]").filter(has=page.locator("input")).last
            if dlg.count() and dlg.is_visible():
                raise UploadError("Facebook chưa nhận đổi tên: " + dlg.inner_text()[:300].replace("\n", " "))
            done.append(f"tên → {name} (đã gửi, chờ Facebook duyệt)")
    return done or ["không có gì thay đổi"]


def facebook_name(page, target_name: str = "") -> str:
    """Tên thật của Trang Facebook (hoặc trang cá nhân nếu tài khoản không đăng lên Trang)."""
    from .facebook import _active_page_id, switch_to_page
    page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if "login" in page.url or page.locator('input[name="email"]').count():
        raise NotLoggedIn("Facebook")
    if target_name and not _active_page_id(page):
        switch_to_page(page, target_name)
    page.goto("https://www.facebook.com/me", wait_until="domcontentloaded")
    try:
        page.wait_for_function(r"document.title && !/^\s*(\(\d+\)\s*)?Facebook\s*$/i.test(document.title)", timeout=30_000)
    except Exception:
        pass
    title = re.sub(r"^\s*\(\d+\)\s*", "", page.title())          # bỏ "(3) " số thông báo
    title = re.sub(r"\s*[|\-–]\s*Facebook\s*$", "", title, flags=re.I).strip()
    if title and title.lower() != "facebook":
        return title
    h1 = page.locator("[role=main] h1").first
    if h1.count() and h1.inner_text().strip():
        return h1.inner_text().strip()
    # Giao diện Trang mới: tiêu đề tab chỉ là "Facebook", tên Trang nằm ở thanh bên trái, ngay dưới "Manage Page"
    try:
        page.locator("[role=navigation] h1").first.wait_for(timeout=10_000)
    except Exception:
        pass
    side = page.evaluate("""() => {
        const vis = (e) => !!(e.offsetWidth || e.offsetHeight);
        const h1 = [...document.querySelectorAll('[role=navigation] h1')].find(vis);
        if (!h1) return '';
        const h2 = [...h1.closest('[role=navigation]').querySelectorAll('h2')].find(vis);
        return h2 ? h2.innerText.trim() : '';
    }""")
    if side:
        return side
    raise UploadError("Facebook: không đọc được tên Trang")


# ---------------------------------------------------------------- YouTube
YT_NAME = "ytcp-channel-editing-channel-name input"


def _yt_profile(page):
    """Mở YouTube Studio > Tuỳ chỉnh > Hồ sơ, trả về ô Tên kênh."""
    page.goto("https://studio.youtube.com/", wait_until="domcontentloaded")
    try:
        page.wait_for_url(re.compile(r"studio\.youtube\.com/channel/UC"), timeout=60_000)
    except Exception:
        if "accounts.google.com" in page.url or "signin" in page.url:
            raise NotLoggedIn("YouTube")
        raise UploadError("YouTube: không mở được YouTube Studio của kênh")
    cid = re.search(r"/channel/(UC[\w-]+)", page.url).group(1)
    page.goto(f"https://studio.youtube.com/channel/{cid}/editing/profile", wait_until="domcontentloaded")
    box = page.locator(YT_NAME).first
    box.wait_for(timeout=60_000)
    page.wait_for_timeout(2000)
    return box


def youtube_name(page) -> str:
    now = _yt_profile(page).input_value().strip()
    if not now:
        raise UploadError("YouTube: không đọc được tên kênh")
    return now


def youtube(page, name: str, avatar: str) -> list[str]:
    avatar = small_avatar(avatar)
    box = _yt_profile(page)
    done = []
    if avatar:
        page.locator("ytcp-profile-image-upload input#file-selector").set_input_files(avatar)
        # Hộp "Tùy chỉnh ảnh" -> Xong. Phải chờ ảnh nạp xong vào khung cắt (bấm sớm thì YouTube bỏ qua), và kiểm tra
        # chính nút Xong đã ẩn (thẻ ytcp-dialog bên ngoài luôn bị coi là "ẩn" nên không dùng để kiểm tra được)
        ok_btn = page.locator("ytcp-dialog#editor-dialog ytcp-button#done-button")
        ok_btn.wait_for(state="visible", timeout=60_000)
        page.wait_for_timeout(3000)
        for _ in range(3):
            ok_btn.click(timeout=30_000)
            try:
                ok_btn.wait_for(state="hidden", timeout=15_000)
                break
            except Exception:
                page.wait_for_timeout(2000)
        else:
            raise UploadError("YouTube: bấm Xong ở hộp cắt ảnh mà hộp không đóng — ảnh chưa được nhận")
        done.append("ảnh đại diện")
    if name and box.input_value().strip() != name:
        if not box.is_editable():
            raise UploadError("YouTube chưa cho đổi tên kênh (tối đa 2 lần trong 14 ngày)")
        # YouTube không nhận giá trị dán thẳng (fill) -> chọn hết rồi gõ từng chữ như người dùng
        box.click()
        box.press("Control+a")
        box.type(name, delay=40)
        page.wait_for_timeout(1500)
        done.append(f"tên → {name}")
    if not done:
        return ["không có gì thay đổi"]
    try:   # nút Xuất bản chỉ bật khi YouTube đã ghi nhận thay đổi
        page.wait_for_function("() => { const b = document.querySelector('ytcp-button#publish-button');"
                               " return b && !b.hasAttribute('disabled') }", timeout=30_000)
    except Exception:
        raise UploadError("YouTube chưa nhận thay đổi (nút Xuất bản vẫn bị khoá)")
    publish = page.locator("ytcp-button#publish-button")
    publish.click(timeout=30_000)
    try:   # xuất bản xong thì nút Xuất bản bị khoá lại (không còn thay đổi chưa lưu)
        page.wait_for_function("() => document.querySelector('ytcp-button#publish-button')?.hasAttribute('disabled')",
                               timeout=90_000)
    except Exception:
        err = page.locator("ytcp-channel-editing-channel-name .error, ytcp-form-input-container[invalid] #error-message")
        msg = err.first.inner_text().strip() if err.count() else ""
        raise UploadError("YouTube chưa xuất bản được thay đổi" + (f": {msg}" if msg else ""))
    page.wait_for_timeout(10_000)   # chờ YouTube lưu xong — tải lại trang ngay sẽ huỷ yêu cầu lưu đang gửi
    if name:
        page.reload(wait_until="domcontentloaded")
        page.locator(YT_NAME).first.wait_for(timeout=60_000)
        page.wait_for_timeout(2000)
        now = page.locator(YT_NAME).first.input_value().strip()
        if now != name:
            raise UploadError(f"YouTube: đã bấm Xuất bản nhưng tên kênh vẫn là '{now}'")
    return done
