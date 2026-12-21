from __future__ import annotations

from app.scrapers.browser_profile import run_with_persistent_context


def scrape_x_url(url: str) -> dict:
    """Extract X tweet + click native 'Translate post' if available + capture replies."""

    def _run(ctx) -> dict:
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3500)

        # Try clicking X's built-in "Translate post" / "Dịch bài đăng" button if present
        for label in ["Translate post", "Dịch bài đăng", "Translate"]:
            btn = page.locator(f'button:has-text("{label}"), span:has-text("{label}")').first
            try:
                if btn.is_visible(timeout=1200):
                    btn.click(timeout=1500)
                    page.wait_for_timeout(1800)
                    break
            except Exception:
                pass

        data = page.evaluate(
            """() => {
              const tweets = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
              const items = tweets.map(t => {
                const nameEl = t.querySelector('[data-testid="User-Name"]');
                const txtEl = t.querySelector('[data-testid="tweetText"]');
                const rawName = nameEl ? nameEl.innerText.split('\\n') : [];
                return {
                  display_name: rawName[0] || 'X User',
                  handle: rawName.find(x => x.startsWith('@')) || '@x_user',
                  text: txtEl ? txtEl.innerText.trim() : '',
                  full_text: t.innerText || ''
                };
              });
              return { title: document.title, items };
            }"""
        )
        page.close()
        return data

    raw = run_with_persistent_context(_run)
    items = raw.get("items", [])
    if not items:
        return {
            "platform": "x",
            "url": url,
            "requires_login_hint": True,
            "x_items": [],
            "message": "Không lấy được tweet từ X (có thể cần đăng nhập X trong Chrome profile trước).",
        }

    x_items = []
    for it in items[:5]:
        txt = (it.get("text") or "").strip()
        if not txt:
            continue
        x_items.append(
            {
                "display_name": it.get("display_name", "X User"),
                "handle": it.get("handle", "@x_user"),
                "original_text": txt,
                "translated_text": txt,
            }
        )

    return {
        "platform": "x",
        "url": url,
        "x_items": x_items,
    }
