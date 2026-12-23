"""Faz 1 uçtan uca testleri: sahte veriyle gerçek sunucu ve gerçek tarayıcı."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    port = free_port()
    env = os.environ | {"SINYAL_SOURCE": "mock", "SINYAL_TEST": "1", "SINYAL_VAR": str(tmp_path)}
    proc = subprocess.Popen([sys.executable, "-m", "sinyal", "--port", str(port)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            if httpx.get(url + "/firsatlar").json()["tarama_saati"]:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    yield url
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv("SINYAL_CHROMIUM") or None)
        yield b
        b.close()


@pytest.fixture
def page(browser, server):
    page = browser.new_page(viewport={"width": 420, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server)
    expect(page.locator(".card")).to_have_count(3)
    yield page
    page.close()
    assert not errors


def test_list_detail_and_full_trade_flow(page):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    expect(page.locator("#dadvice")).to_contain_text("Hacim artarken")
    expect(page.locator("#closebtn")).to_be_disabled()
    page.locator("#openbtn").click()
    expect(page.locator("#closebtn")).to_be_enabled()
    expect(page.locator("#open .trade")).to_have_count(1)
    page.locator("#closebtn").click()
    page.locator("#cno").click()                       # vazgeçince kapanmaz
    expect(page.locator("#open .trade")).to_have_count(1)
    page.locator("#closebtn").click()
    page.locator("#cyes").click()
    expect(page.locator("#open .trade")).to_have_count(0)
    expect(page.locator("#closed .trade")).to_have_count(1)


def test_every_button(page):
    page.locator(".card[data-symbol='SOL/USDT']").click()
    for kind, text in (("DIP", "desteğe"), ("AL", "net bir fırsat görmüyorum"),
                       ("SAT", "net bir fırsat görmüyorum"), ("TEP", "net bir fırsat görmüyorum")):
        page.locator(f"[data-kind='{kind}']").click()
        expect(page.locator("#dadvice")).to_contain_text(text)
    expect(page.locator("#openbtn")).to_be_disabled()      # geçerli öneri yokken basılamaz
    page.locator("[data-kind='DIP']").click()
    page.locator("#openbtn").click()                       # bekleyen limit emir
    expect(page.locator("#open .trade")).to_contain_text("bekliyor")
    page.locator("#closebtn").click()
    page.locator("#cyes").click()
    expect(page.locator("#open .trade")).to_have_count(0)


def test_take_profit_on_open_long(page, server):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    page.locator("#openbtn").click()
    expect(page.locator("#closebtn")).to_be_enabled()
    # Kırılımda yukarıda direnç yok: kâr al seviyesi de yok.
    page.locator("[data-kind='TEP']").click()
    expect(page.locator("#dadvice")).to_contain_text("net bir fırsat görmüyorum")


def test_double_click_opens_one_trade(page, server):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    page.locator("#openbtn").dblclick()
    expect(page.locator("#open .trade")).to_have_count(1)
    card = next(c for c in httpx.get(server + "/firsatlar").json()["kartlar"] if c["sembol"] == "ETH/USDT")
    a = httpx.post(server + "/islem/ac", json={"oneri_id": card["id"]}).json()
    b = httpx.post(server + "/islem/ac", json={"oneri_id": card["id"]}).json()
    assert a["id"] == b["id"]
    assert len(httpx.get(server + "/islemler").json()["acik"]) == 1


def test_price_drift_renews_proposal(page, server):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    expect(page.locator("#openbtn")).to_be_enabled()
    httpx.post(server + "/test/fiyat", json={"sembol": "ETH/USDT", "fiyat": 3440})
    page.locator("#openbtn").click()
    expect(page.locator("#toast")).to_contain_text("yenilendi")
    expect(page.locator("#open .trade")).to_have_count(0)
    page.locator("#openbtn").click()
    expect(page.locator("#open .trade")).to_have_count(1)


def test_expired_proposal_is_not_opened(page, server):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    expect(page.locator("#openbtn")).to_be_enabled()
    httpx.post(server + "/test/ilerlet", json={"dakika": 61})
    page.locator("#openbtn").click()
    expect(page.locator("#toast")).to_contain_text("süresi doldu")
    assert httpx.get(server + "/islemler").json()["acik"] == []


def test_stop_closes_trade(page, server):
    page.locator(".card[data-symbol='ETH/USDT']").click()
    page.locator("#openbtn").click()
    expect(page.locator("#open .trade")).to_have_count(1)
    httpx.post(server + "/test/fiyat", json={"sembol": "ETH/USDT", "fiyat": 3300})
    page.reload()
    expect(page.locator("#closed .trade")).to_have_count(1)
    assert "Zarar durdur" in page.locator("#closed .trade").text_content()


def test_no_signal_screen_and_search(page, server):
    httpx.post(server + "/test/senaryo", json={"ad": "bos"})
    expect(page.locator(".card")).to_have_count(0)
    expect(page.locator("#cards")).to_contain_text("Şu an net bir fırsat görmüyorum. Bir sonraki tarama saat")
    page.fill("#q", "link")
    page.press("#q", "Enter")
    expect(page.locator("#dstate")).to_contain_text("izleniyor, şu an fırsat yok")
    page.locator("#dclose").click()
    page.fill("#q", "doge")
    page.press("#q", "Enter")
    expect(page.locator("#dstate")).to_contain_text("verisi yetersiz, değerlendirilmiyor")
    expect(page.locator("[data-kind='AL']")).to_be_disabled()


def test_weekly_summary_and_touch_targets(page):
    page.locator("#weekly").click()
    expect(page.locator("#weeklytext")).to_contain_text("Son 7 günde 3 öneri")
    page.locator(".card[data-symbol='ETH/USDT']").click()
    for box in page.locator("#detail button").all():
        assert box.bounding_box()["height"] >= 56
