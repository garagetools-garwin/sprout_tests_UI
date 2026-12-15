import os
import re

import allure
from playwright.sync_api import Page

class MyOrdersPage:
    def __init__(self, page: Page):
        self.page = page

    PATH = "/request-list/user"

    # NEW_ORDER_IDENTIFICATOR = ".new-indicator"
    NEW_ORDER_IDENTIFICATOR = ".new-indicator + .ff-medium.fs-s.ellipsis"
    ORDER_NUMBER = ".ff-medium.fs-s.ellipsis"

    def open(self, base_url):
        with allure.step(f"Открываю {base_url + self.PATH}"):
            return self.page.goto(base_url + self.PATH)

    @allure.step("Получаю номер созданной заявки из списка моих заказов")
    def get_order_number(self, base_url, comment):
        requests_url = base_url.rstrip("/") + "/api/request/list"

        with self.page.expect_response(
                lambda r: r.request.method == "POST" and r.url == requests_url,
                timeout=20000,
        ) as result:
            self.open(base_url)

        response = result.value
        assert response.ok, f"Не загрузился список заказов: HTTP {response.status}"

        matches = [
            order for order in response.json()["data"]
            if order.get("comment") == comment
        ]
        assert len(matches) == 1, (
            f"Ожидалась одна заявка с комментарием {comment!r}, "
            f"найдено {len(matches)}"
        )

        request_id = int(matches[0]["id"])
        row = self.page.locator(f'tr[data-row-key="{request_id}"]')
        order_number = row.get_by_text(re.compile(rf"^#\d+-{request_id}$"))
        number = order_number.inner_text(timeout=10000).strip()
        assert number.endswith(f"-{request_id}"), f"Неожиданный номер заявки: {number}"
        print(f"Создана заявка {number}")
        return number


