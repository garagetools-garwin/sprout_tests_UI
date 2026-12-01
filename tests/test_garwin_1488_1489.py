"""
UI-приёмка GARWIN-1488 (сортировка по цене, пустой поиск, склады в карточке, поиск компаний продавцом)
и GARWIN-1489 (форматирование описаний товаров).

Все тесты только читают данные стенда: без корзин, заказов и изменения реквизитов.
Товары — из каталога «Продавец ДЛЯ АВТОТЕСТОВ» (catalogId 9), ID совпадают с продом (PROD_DATA_HOSTS).
"""
import json
import re

import allure
import pytest

from page_opjects.autorization_page import AutorizationPage

CATALOG_ID = 9
SEARCH_PLACEHOLDER = "Искать по названию или артикулу товара"
# Товары с известным описанием (стейдж, 27.11.2026)
GOOD_RICH_LIST = 95014          # <p>, <strong>, <ul><li>, <br />
GOOD_LITERAL_BRACKETS = 244459  # «Пластиковый кейс <824952-9>» — угловые скобки как текст
GOOD_TWO_STOCKS = 101113        # два склада с разным сроком


def _login_buyer(page_fixture, base_url):
    page = page_fixture()
    page.set_viewport_size({"width": 1440, "height": 1000})
    auth = AutorizationPage(page)
    auth.open(base_url)
    auth.admin_buyer_authorize()
    return page


def _visible_price(item):
    """Цена, по которой покупатель видит и сортирует товар: с НДС в режимах with_vat/both, иначе без."""
    if item.get("priceDisplayMode") == "without_vat":
        return item["price"]
    return item["priceWithTaxes"]


def _search(page, base_url, text):
    page.goto(f"{base_url}/catalog/{CATALOG_ID}")
    with page.expect_response(lambda r: "/api/good/list" in r.url and r.request.method == "POST", timeout=30000):
        page.get_by_placeholder(SEARCH_PLACEHOLDER).fill(text)
        page.keyboard.press("Enter")


@allure.title("1488-C01/C03: сортировка по цене монотонна на 3 страницах поиска, без дублей (ASC и DESC)")
@allure.tag("AI", "claude", "GARWIN-1488", "catalog-sort")
@pytest.mark.ai
@pytest.mark.claude
@pytest.mark.parametrize("clicks, direction", [(1, "ASC"), (2, "DESC")])
def test_price_sort_is_monotonic_across_pages(base_url, page_fixture, clicks, direction):
    page = _login_buyer(page_fixture, base_url)
    _search(page, base_url, "набор")
    pages = []

    def on_resp(r):
        if "/api/good/list" in r.url and r.request.method == "POST":
            body = json.loads(r.request.post_data or "{}")
            if body.get("orderField") == "price" and body.get("orderDirection") == direction:
                pages.append((body.get("offset"), r.json()))

    page.on("response", on_resp)
    with allure.step(f"Сортировка «По цене» {direction}"):
        for _ in range(clicks):
            with page.expect_response(lambda r: "/api/good/list" in r.url, timeout=30000):
                page.get_by_text("По цене", exact=True).click()
    with allure.step("Догружаю ещё 2 страницы прокруткой"):
        for _ in range(2):
            with page.expect_response(lambda r: "/api/good/list" in r.url, timeout=30000):
                page.locator("tr.ant-table-row:visible").last.scroll_into_view_if_needed()

    page.remove_listener("response", on_resp)
    pages.sort(key=lambda p: p[0])
    offsets = [o for o, _ in pages]
    items = [i for _, b in pages for i in b["data"]]
    allure.attach(json.dumps([(o, [(i["id"], _visible_price(i)) for i in b["data"]]) for o, b in pages], ensure_ascii=False),
                  "страницы: offset → (id, цена)", allure.attachment_type.JSON)

    assert offsets[:3] == [0, 20, 40], f"Ожидались страницы offset 0/20/40, получены {offsets}"
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids)), "В выдаче есть повторяющиеся товары на стыке страниц"
    prices = [_visible_price(i) for i in items]
    expected = sorted(prices, reverse=(direction == "DESC"))
    assert prices == expected, f"Цены не монотонны ({direction}): {prices}"


@allure.title("1488-C06: пустой поиск и пробелы не отправляют запрос и не меняют выдачу")
@allure.tag("AI", "claude", "GARWIN-1488", "search")
@pytest.mark.ai
@pytest.mark.claude
def test_blank_search_does_nothing(base_url, page_fixture):
    page = _login_buyer(page_fixture, base_url)
    page.goto(f"{base_url}/catalog/{CATALOG_ID}/3052")
    page.locator("tr.ant-table-row").first.wait_for(timeout=30000)
    url_before = page.url
    rows_before = page.locator("tr.ant-table-row").count()
    requests = []
    page.on("request", lambda r: requests.append(r.url) if "/api/good/list" in r.url else None)
    search = page.get_by_placeholder(SEARCH_PLACEHOLDER)
    for value, how in (("", "Enter"), ("   ", "Enter"), ("   ", "кнопка")):
        with allure.step(f"Поиск {value!r} через {how}"):
            search.fill(value)
            if how == "Enter":
                search.press("Enter")
            else:
                page.locator("button:has(svg.icon-search-white)").first.click()
            page.wait_for_timeout(1500)
    assert not requests, f"Пустой поиск отправил запросы списка товаров: {requests}"
    assert page.url == url_before, f"URL изменился: {page.url}"
    assert page.locator("tr.ant-table-row").count() == rows_before, "Выдача изменилась после пустого поиска"


@allure.title("1488-G01: в карточке товара постоянно показано наличие по складам — как в API, по сроку")
@allure.tag("AI", "claude", "GARWIN-1488", "good-card")
@pytest.mark.ai
@pytest.mark.claude
def test_good_card_shows_all_stocks_sorted(base_url, page_fixture):
    page = _login_buyer(page_fixture, base_url)
    with page.expect_response(lambda r: re.search(rf"/api/good/{GOOD_TWO_STOCKS}(\?|$)", r.url) is not None
                              and r.request.method == "GET", timeout=30000) as resp:
        page.goto(f"{base_url}/good/{GOOD_TWO_STOCKS}")
    remains = resp.value.json().get("remains") or []
    header = page.get_by_text("Наличие по складам", exact=True)
    header.wait_for(timeout=15000)
    block = header.locator("xpath=..").inner_text()
    allure.attach(block, "блок «Наличие по складам»", allure.attachment_type.TEXT)
    assert len(remains) >= 2, f"Ожидалось минимум 2 склада у товара {GOOD_TWO_STOCKS}, API: {remains}"
    positions = []
    for r in remains:
        assert r["stockName"] in block, f"Склад «{r['stockName']}» из API не показан в карточке"
        assert f"{r['count']} шт" in block, f"Количество {r['count']} шт склада «{r['stockName']}» не показано"
        positions.append((block.index(r["stockName"]), r["deliveryInDays"]))
    days_in_ui_order = [d for _, d in sorted(positions)]
    assert days_in_ui_order == sorted(days_in_ui_order), f"Склады не упорядочены по сроку: {days_in_ui_order}"


@allure.title("1488-S01: продавец ищет корзины по компании, номеру и почте; компания сохраняется в URL")
@allure.tag("AI", "claude", "GARWIN-1488", "seller-search")
@pytest.mark.ai
@pytest.mark.claude
def test_seller_basket_search_by_company(base_url, page_fixture):
    page = page_fixture()
    page.set_viewport_size({"width": 1440, "height": 1000})
    auth = AutorizationPage(page)
    auth.open(base_url)
    auth.admin_seller_authorize()
    page.goto(f"{base_url}/active-basket-list")
    page.locator("tr.ant-table-row").first.wait_for(timeout=30000)

    with allure.step("Выбираю компанию через поиск в селекторе"):
        page.locator(".ant-select").filter(has_text="Все компании").first.click()
        page.get_by_placeholder("Поиск компании").fill("Покупатель ДЛЯ")
        with page.expect_response(lambda r: "/api/basket?" in r.url and "accountId=" in r.url, timeout=30000) as resp:
            page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option") \
                .filter(has_text="Покупатель ДЛЯ АВТОТЕСТОВ").first.click()
        assert "accountId=" in page.url, f"Компания не сохранилась в URL: {page.url}"
        # Корзины только выбранной компании: у продавца на стейдже есть и вторая компания-клиент
        company_total = resp.value.json().get("count")

    search = page.get_by_placeholder("Введите компанию, почту, номер корзины или ФИО пользователя")
    for query, expected in (("Покупатель ДЛЯ АВТОТЕСТОВ", company_total), ("testgarwin_yur+3", 1), ("нетакойкомпании", 0)):
        with allure.step(f"Общий поиск «{query}»"):
            with page.expect_response(lambda r: "/api/basket?" in r.url and "search=" in r.url, timeout=30000) as resp:
                search.fill(query)
                search.press("Enter")
            count = resp.value.json().get("count")
            assert count == expected, f"Поиск «{query}»: count={count}, ожидалось {expected}"


@allure.title("1489-A02/A08: описание с HTML показывается форматированным, буквальные «<цифры>» сохраняются")
@allure.tag("AI", "claude", "GARWIN-1489", "description")
@pytest.mark.ai
@pytest.mark.claude
@pytest.mark.parametrize("good_id", [GOOD_RICH_LIST, GOOD_LITERAL_BRACKETS])
def test_good_description_rendering(base_url, page_fixture, good_id):
    page = _login_buyer(page_fixture, base_url)
    with page.expect_response(lambda r: re.search(rf"/api/good/{good_id}(\?|$)", r.url) is not None
                              and r.request.method == "GET", timeout=30000) as resp:
        page.goto(f"{base_url}/good/{good_id}")
    api = resp.value.json()
    desc = page.locator(".good-description").first
    desc.wait_for(state="attached", timeout=15000)
    text = desc.inner_text()
    html = desc.inner_html()
    allure.attach(html, "DOM описания", allure.attachment_type.TEXT)

    assert "descriptionHtml" in api, "API не вернул descriptionHtml"
    for literal in ("<p>", "<li>", "<br", "</", "&lt;p", "&amp;"):
        assert literal not in text, f"В тексте описания видна разметка «{literal}»"
    if good_id == GOOD_RICH_LIST:
        assert desc.locator("li").count() >= 3, "Список из описания не отрисован пунктами"
        assert desc.locator("strong, b").count() >= 1, "Выделение жирным не отрисовано"
    if good_id == GOOD_LITERAL_BRACKETS:
        assert "<824952-9>" in text, f"Буквальное «<824952-9>» потеряно в карточке: {text[:200]}"
        assert "<824952-9>" in (api.get("description") or ""), "Буквальное «<824952-9>» потеряно в API description"


_FONT_JS = """(sel) => [...document.querySelectorAll(sel)]
    .filter(e => e.getBoundingClientRect().width > 0
                 && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1))
    .map(e => { const c = getComputedStyle(e);
                return {text: e.textContent.trim().slice(0, 40), family: c.fontFamily.split(',')[0].replace(/['"]/g, ''),
                        size: c.fontSize}; })"""


def _fonts(page, selector):
    items = page.evaluate(_FONT_JS, selector)
    allure.attach(json.dumps(items, ensure_ascii=False, indent=1), f"шрифты {selector}", allure.attachment_type.JSON)
    return items


@allure.title("1489-макет: весь текст описания набран Onest 16px, как в макете (Item's Description)")
@allure.tag("AI", "claude", "GARWIN-1489", "description", "design")
@pytest.mark.ai
@pytest.mark.claude
def test_good_description_font_matches_design(base_url, page_fixture):
    page = _login_buyer(page_fixture, base_url)
    page.goto(f"{base_url}/good/{GOOD_RICH_LIST}")
    page.locator(".good-description li").first.wait_for(state="attached", timeout=20000)
    items = _fonts(page, ".good-description, .good-description *")
    wrong = [i for i in items if not i["family"].startswith("Onest") or i["size"] != "16px"]
    assert not wrong, f"Текст описания не Onest 16px: {wrong[:5]}"


@allure.title("1488-макет: панель фильтров и сортировки каталога набрана Onest, без Roboto")
@allure.tag("AI", "claude", "GARWIN-1488", "catalog-sort", "design")
@pytest.mark.ai
@pytest.mark.claude
@pytest.mark.xfail(strict=True, reason="О8: чипы сортировки, подписи селектов и Таблица/Плитки наследуют Roboto из body *")
def test_catalog_filter_bar_font_matches_design(base_url, page_fixture):
    page = _login_buyer(page_fixture, base_url)
    _search(page, base_url, "сверло")
    page.locator(".catalog-control-chip").first.wait_for(timeout=30000)
    items = _fonts(page, ".catalog-filter-bar, .catalog-filter-bar *")
    assert items, "Панель фильтров каталога не найдена"
    roboto = [i for i in items if i["family"].startswith("Roboto")]
    assert not roboto, f"В панели фильтров текст набран Roboto: {roboto}"


COMPANY_MAIN = "Покупатель ДЛЯ АВТОТЕСТОВ"
COMPANY_SECOND = "Покупатель 2 ДЛЯ АВТОТЕСТОВ"  # стейдж: аккаунт 608 (testgarwin_yur+buyer2), договор 596 с тестовым продавцом


@allure.title("1488-S01/S02: продавец переключается между двумя компаниями; выбор сохраняется в URL, после возврата и перезагрузки")
@allure.tag("AI", "claude", "GARWIN-1488", "seller-search")
@pytest.mark.ai
@pytest.mark.claude
@pytest.mark.parametrize("path, list_api", [("/active-basket-list", "/api/basket?"),
                                             ("/request-list/seller_manager", "/api/request")])
def test_seller_switches_between_two_companies(base_url, page_fixture, path, list_api):
    page = page_fixture()
    page.set_viewport_size({"width": 1440, "height": 1000})
    auth = AutorizationPage(page)
    auth.open(base_url)
    auth.admin_seller_authorize()
    page.goto(f"{base_url}{path}")
    page.locator("tr.ant-table-row").first.wait_for(timeout=60000)
    selector = page.locator(".ant-select").filter(has_text="Все компании").first
    options = page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option")

    def choose(name):
        page.locator(".ant-select").filter(has=page.locator(".ant-select-selection-item")) \
            .filter(has_text=re.compile("Все компании|ДЛЯ АВТОТЕСТОВ")).first.click()
        page.get_by_placeholder("Поиск компании").fill(name.split(" ДЛЯ")[0])
        if not options.filter(has_text=name).count():
            pytest.skip(f"У продавца нет компании «{name}» (вторая компания есть только на стейдже)")
        with page.expect_response(lambda r: list_api in r.url and r.status == 200, timeout=60000):
            options.filter(has_text=re.compile("^" + re.escape(name))).first.click()
        page.wait_for_timeout(1500)
        return re.search(r"accountId=(\d+)", page.url)

    with allure.step(f"Выбираю «{COMPANY_SECOND}»"):
        second = choose(COMPANY_SECOND)
        assert second, f"Компания не попала в URL: {page.url}"
        assert page.locator("tr.ant-table-row").count() >= 1, "У второй компании нет корзин/заказов — данные стейджа изменились"
    with allure.step(f"Переключаюсь на «{COMPANY_MAIN}»"):
        main = choose(COMPANY_MAIN)
        assert main and main.group(1) != second.group(1), f"accountId в URL не сменился: {page.url}"
    with allure.step("Возвращаюсь ко второй компании, открываю документ и иду назад"):
        choose(COMPANY_SECOND)
        page.locator("tr.ant-table-row").first.locator("a, button").last.click()
        page.wait_for_url(lambda u: u.split("?")[0].rstrip("/") != f"{base_url}{path}".rstrip("/"), timeout=30000)
        page.go_back()
        page.locator("tr.ant-table-row").first.wait_for(timeout=60000)
        assert f"accountId={second.group(1)}" in page.url, f"После возврата выбор компании потерян: {page.url}"
    with allure.step("Перезагружаю страницу"):
        page.reload()
        page.locator("tr.ant-table-row").first.wait_for(timeout=60000)
        assert f"accountId={second.group(1)}" in page.url, f"После перезагрузки выбор компании потерян: {page.url}"
        assert COMPANY_SECOND in page.locator(".ant-select-selection-item").all_inner_texts().__str__(), \
            "В селекторе не отображается выбранная компания"
