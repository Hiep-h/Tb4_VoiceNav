"""Screenshots + checks of the customer web with mock data (no Supabase), Playwright.

    python3 -m http.server 8765 --directory cloud/web &
    OUT=/tmp python3 cloud/tests/preview_shots.py

Checks: no console errors, no sideways scrolling at 320-1280 px, the live update shows the QR,
order -> cancel flow, wrong password message, keyboard focus. Not run by pytest (needs a
browser and a server).
"""

import asyncio
import os
from urllib.parse import urlparse

from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
MOCK = open(os.path.join(HERE, 'mock_db.js'), encoding='utf-8').read()
OUT = os.environ.get('OUT', '/tmp')
BASE = os.environ.get('BASE', 'http://localhost:8765')


async def page_for(browser, url, vw=390, vh=844, dark=False):
    ctx = await browser.new_context(viewport={'width': vw, 'height': vh},
                                    color_scheme='dark' if dark else 'light')
    pg = await ctx.new_page()
    errs = []
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append(str(e)))

    async def inject(route):
        r = await route.fetch()
        html = (await r.text()).replace(
            '<script src="db.js"></script>',
            '<script>' + MOCK + '</script><script src="db.js"></script>')
        await route.fulfill(response=r, body=html)

    await pg.route(lambda u: urlparse(u).path in ('/', '/index.html'), inject)
    await pg.goto(url)
    await pg.wait_for_timeout(900)
    return pg, errs


async def main():
    shots = [
        ('auth', '?as=none', {}), ('gui', '?as=khach#gui', {}), ('don', '?as=khach#don', {}),
        ('chitiet', '?as=khach#don/12', {}), ('chitiet_dark', '?as=khach#don/12', {'dark': True}),
        ('don_desktop', '?as=khach#don', {'vw': 1280, 'vh': 900}),
        ('cho_duyet', '?as=khach#don/13', {}),
        ('narrow', '?as=khach#gui', {'vw': 320}),
    ]
    problems = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, q, kw in shots:
            pg, errs = await page_for(b, f'{BASE}/{q}', **kw)
            await pg.screenshot(path=f'{OUT}/cloud_{name}.png', full_page=True)
            wide = await pg.evaluate('document.documentElement.scrollWidth > window.innerWidth')
            problems += [f'{name}: {e}' for e in errs] + ([f'{name}: tràn ngang'] if wide else [])
        pg, errs = await page_for(b, f'{BASE}/?as=khach&live=1#don/12')
        await pg.wait_for_timeout(7000)
        await pg.screenshot(path=f'{OUT}/cloud_live.png', full_page=True)
        print('live:', await pg.inner_text('#d-main'), '| QR:', await pg.is_visible('#d-verify'))
        pg2, e2 = await page_for(b, f'{BASE}/?as=op#gui')
        await pg2.select_option('#f-src', 'A')
        await pg2.select_option('#f-dst', 'C')
        await pg2.fill('#f-to', 'Lan')
        await pg2.click('#btn-order')
        await pg2.wait_for_timeout(600)
        print('order:', await pg2.evaluate('location.hash'), await pg2.inner_text('#d-main'))
        await pg2.click('#btn-cancel')
        await pg2.click('#btn-cancel-yes')
        await pg2.wait_for_timeout(400)
        print('cancel:', await pg2.inner_text('#d-main'))
        pg3, e3 = await page_for(b, f'{BASE}/?as=none')
        await pg3.fill('#auth-email', 'an@uet.vn')
        await pg3.fill('#auth-pass', 'saimatkhau')
        await pg3.click('#auth-submit')
        await pg3.wait_for_timeout(400)
        print('wrong password:', await pg3.inner_text('#auth-msg'))
        await pg3.fill('#auth-pass', 'matkhau1')
        await pg3.click('#auth-submit')
        await pg3.wait_for_timeout(900)
        print('logged in:', await pg3.is_visible('#view-app'))
        await pg3.keyboard.press('Tab')
        print('first Tab:', await pg3.evaluate('document.activeElement.outerHTML.slice(0, 60)'))
        problems += errs + e2 + e3
        await b.close()
    print('PROBLEMS:', problems or 'none')
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
