# -*- coding: utf-8 -*-
"""
ltikorea.buk.io 크롤러
- 채널 la3004의 buk 타입(텍스트 추출 가능) 책을 대상으로
- 각 책의 앞 콘텐츠 섹션 5개를 뷰어 iframe에서 복호화된 텍스트로 긁어
- 책마다 markdown 파일 1개로 저장한다.
뷰어 URL(/@{bid}/{iid})로 직접 진입하므로 상세페이지 팝업이 뜨지 않고 로그인도 불필요.
"""
import os, re, json, time, sys
import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

# ---- 설정 --------------------------------------------------------------
EID = "la3004"
TAB_IDS = [22, 23, 24]          # buk 타입 책이 있는 탭
SECTIONS_PER_BOOK = 5           # 각 책에서 가져올 앞 콘텐츠 섹션 수
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "md_books")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
BASE = "https://ltikorea.buk.io"
SECTION_TIMEOUT = 15            # 섹션 로딩 최대 대기(초)
MIN_TEXT_LEN = 25              # 이 길이 미만이면 '빈 섹션'으로 간주하고 건너뜀

os.makedirs(OUT_DIR, exist_ok=True)
session = requests.Session()
session.headers.update({"User-Agent": UA})


def slugify(s, maxlen=60):
    s = re.sub(r"[\\/:*?\"<>|\n\r\t]+", " ", s or "").strip()
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen] or "book"


def get_book_list():
    """대상 탭들에서 buk 타입 책 목록(bid, title, author, tab)을 순서대로 수집."""
    books, seen = [], set()
    for tab in TAB_IDS:
        url = f"{BASE}/api/1.0/library/list"
        params = {"eid": EID, "limit": 500, "offset": 0,
                  "order_by": "date", "tabId": tab, "hr": 1}
        r = session.get(url, params=params, timeout=30)
        r.raise_for_status()
        for it in r.json().get("items", []):
            if it.get("type") != "buk":
                continue
            bid = it["bid"]
            if bid in seen:
                continue
            seen.add(bid)
            books.append({"bid": bid, "title": it.get("title", ""),
                          "author": it.get("author", ""), "tab": tab})
    return books


def get_book_meta(bid):
    """buk.json에서 메타와 섹션(items) 목록을 가져온다."""
    r = session.get(f"{BASE}/@{bid}/buk.json", timeout=30)
    r.raise_for_status()
    d = r.json()
    meta = d.get("meta", {})
    items = d.get("items", [])
    return meta, items


def pick_sections(items):
    """표지를 제외한 앞쪽 콘텐츠 섹션 iid를 순서대로 반환(비어있으면 실행 중 건너뜀)."""
    out = []
    for it in items:
        iid = str(it.get("iid", ""))
        if not iid or iid.lower() == "cover":
            continue
        out.append({"iid": iid, "title": (it.get("title") or "").strip()})
    return out


def read_section_text(driver, bid, iid):
    """뷰어에 진입해 iframe 안의 복호화된 본문 텍스트를 반환."""
    driver.get(f"{BASE}/@{bid}/{iid}")
    deadline = time.time() + SECTION_TIMEOUT
    text = ""
    while time.time() < deadline:
        time.sleep(0.8)
        try:
            driver.switch_to.default_content()
            frames = driver.find_elements(By.TAG_NAME, "iframe")
            if not frames:
                continue
            driver.switch_to.frame(frames[0])
            text = driver.execute_script(
                "return document.body ? document.body.innerText : '';") or ""
            driver.switch_to.default_content()
            if len(text.strip()) >= MIN_TEXT_LEN:
                break
        except Exception:
            driver.switch_to.default_content()
    return text


def text_to_markdown(section_title, raw_text):
    """innerText를 문단 단위 markdown으로 정리. 첫 줄이 제목과 같으면 제거."""
    lines = [ln.strip() for ln in raw_text.splitlines()]
    lines = [ln for ln in lines if ln]  # 빈 줄(스페이서 <p><br>) 제거
    if lines and section_title and lines[0] == section_title:
        lines = lines[1:]
    body = "\n\n".join(lines)
    head = f"## {section_title}\n\n" if section_title else ""
    return (head + body).strip()


def make_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1400,1000")
    opts.add_argument(f"--user-agent={UA}")
    opts.add_argument("--log-level=3")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    d = webdriver.Chrome(options=opts)
    d.set_page_load_timeout(60)
    return d


def main():
    books = get_book_list()
    print(f"대상 책(buk 타입): {len(books)}권")
    driver = make_driver()
    ok, skip, fail = 0, 0, 0
    try:
        for n, b in enumerate(books, 1):
            bid, title, author = b["bid"], b["title"], b["author"]
            fname = f"{bid}_{slugify(title)}.md"
            fpath = os.path.join(OUT_DIR, fname)
            if os.path.exists(fpath) and os.path.getsize(fpath) > 0:
                print(f"[{n:>3}/{len(books)}] SKIP (이미 있음) {bid} {title[:40]}")
                skip += 1
                continue
            try:
                meta, items = get_book_meta(bid)
                m_title = meta.get("title") or title
                m_author = meta.get("author") or author
                m_desc = (meta.get("description") or "").strip()
                sections = pick_sections(items)

                parts = [f"# {m_title}", ""]
                if m_author:
                    parts.append(f"**저자:** {m_author}  ")
                parts.append(f"**출처:** {BASE}/@{bid}  ")
                parts.append(f"**책 ID:** {bid}  ")
                if m_desc:
                    parts.append(f"\n> {m_desc}\n")
                parts.append("")

                collected = 0
                for s in sections:
                    if collected >= SECTIONS_PER_BOOK:
                        break
                    raw = read_section_text(driver, bid, s["iid"])
                    if len(raw.strip()) < MIN_TEXT_LEN:
                        continue  # 빈 섹션 건너뜀
                    md = text_to_markdown(s["title"], raw)
                    parts.append(md)
                    parts.append("\n---\n")
                    collected += 1

                if collected == 0:
                    print(f"[{n:>3}/{len(books)}] FAIL (본문 없음) {bid} {title[:40]}")
                    fail += 1
                    continue

                with open(fpath, "w", encoding="utf-8") as f:
                    f.write("\n".join(parts).rstrip() + "\n")
                print(f"[{n:>3}/{len(books)}] OK  {bid} 섹션{collected}개 -> {fname}")
                ok += 1
            except Exception as e:
                print(f"[{n:>3}/{len(books)}] ERROR {bid}: {e}")
                fail += 1
    finally:
        driver.quit()
    print(f"\n완료: 성공 {ok} / 건너뜀 {skip} / 실패 {fail}  (출력: {OUT_DIR})")


if __name__ == "__main__":
    main()
