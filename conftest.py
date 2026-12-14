from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import allure
import pytest
from dotenv import load_dotenv
import os
from urllib.parse import urlparse
import re
import json
import pyperclip
from datetime import datetime
from playwright.sync_api import Browser, BrowserContext, Page, expect, TimeoutError as PlaywrightTimeoutError

from page_opjects.autorization_page import AutorizationPage
from page_opjects.home_page import HomePage
from page_opjects.settings_page.general_settings_page import GeneralSettingsPage
from page_opjects.settings_page.legal_entities_settings_page import LegalEntitiesPage
from page_opjects.settings_page.subdivisions_page.subdivisions_settings_page import SubdivisionsSettingsPage, \
    SubdivisionUserCard, SubdivisionUsersPage, AddUserToSubdivisionModal, SubdivisionAddressesPage
from page_opjects.settings_page.users_settings_page import UsersSettingsPage

load_dotenv()  # Загружаем переменные из .env

AUTH_USERNAME = os.getenv("AUTH_USERNAME")
AUTH_PASSWORD = os.getenv("AUTH_PASSWORD")

# Прокси включён. Адрес и учётка — в .env (PROXY_*).
# Если прокси не отвечает, ниже сработает авто-фолбэк на прямой запуск с предупреждением.
PROXY_ENABLED = True

PROXY_HOST = os.getenv("PROXY_HOST")
PROXY_PORT = os.getenv("PROXY_PORT")
PROXY_USER = os.getenv("PROXY_USER")
PROXY_PASS = os.getenv("PROXY_PASS")

proxy_settings = {
    "server": f"http://{PROXY_HOST}:{PROXY_PORT}",
    "username": PROXY_USER,
    "password": PROXY_PASS
}


def _proxy_is_reachable(host: str, port: str, timeout: float = 5.0) -> bool:
    """Проверяет, отвечает ли прокси по TCP."""
    if not host or not port:
        return False
    import socket
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((str(host).strip(), int(str(port).strip())))
        return True
    except Exception:
        return False
    finally:
        sock.close()


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args, request):
    """
    Подключает прокси к браузеру.

    Если прокси не отвечает, тесты запускаются напрямую: иначе КАЖДЫЙ тест
    падает с net::ERR_TIMED_OUT ещё на page.goto, и разобрать настоящие
    причины падений невозможно.

    Отключить прокси принудительно: pytest --no-proxy
    """
    if not PROXY_ENABLED:
        print("[PROXY] отключён временно (PROXY_ENABLED = False в conftest.py), идём напрямую")
        return browser_type_launch_args

    if request.config.getoption("--no-proxy"):
        print("[PROXY] отключён ключом --no-proxy, идём напрямую")
        return browser_type_launch_args

    # Стейдж под HTTP Basic Auth превью: если браузер запущен через прокси с логином/паролем,
    # Chromium в Playwright не отправляет http_credentials сайта -> 401 (проверено в CI, Playwright 1.52).
    # Стейджу прокси не нужен, поэтому для него прокси отключаем.
    if PREVIEW_USER and is_preview_host(request.config.getoption("--url")):
        print("[PROXY] Стейдж с Basic Auth превью — прокси отключен")
        return browser_type_launch_args

    if not PROXY_HOST:
        print("[PROXY] PROXY_HOST не задан в .env, идём напрямую")
        return browser_type_launch_args

    if not _proxy_is_reachable(PROXY_HOST, PROXY_PORT):
        print(
            f"[PROXY] ВНИМАНИЕ: прокси {PROXY_HOST}:{PROXY_PORT} не отвечает. "
            f"Запускаюсь напрямую. Если тесты требуют прокси, поднимите его или "
            f"обновите PROXY_HOST/PROXY_PORT в .env"
        )
        return browser_type_launch_args

    return {
        **browser_type_launch_args,
        "proxy": proxy_settings,
    }

CATEGORY_KEYS = {
    "in_stock(Screwdrivers)":      {"prod": "/catalog/9/3059", "stage": "/catalog/4/3074"},
    "on_request(Air-powered syringes(пневмошприцы))":    {"prod": "/catalog/9/2980", "stage": "/catalog/4/2118"},
    "Адаптеры для биметаллических коронок RUNTEC":    {"prod": "/catalog/9/3707", "stage": "/catalog/4/2343"},
    "bits": {"prod": "/catalog/9/3052", "stage": "/catalog/4/3070"}
}

# Обратный словарь: prod-путь → ключ
PROD_PATH_TO_KEY = {paths["prod"]: key for key, paths in CATEGORY_KEYS.items()}

def get_category_url_by_key(base_url: str, key: str) -> str:
    """
    Возвращает полный URL категории по логическому ключу ИЛИ prod-пути.
    Если передан prod-путь, автоматически находит соответствующий ключ.
    """
    env = get_env_from_url(base_url)
    # Если передан prod-путь (начинается с "/catalog/"), преобразуем в ключ
    if key.startswith("/catalog/"):
        key = PROD_PATH_TO_KEY.get(key, key)  # если не найден, вернётся как есть
    return f"{base_url.rstrip('/')}{CATEGORY_KEYS[key][env]}"



# @pytest.fixture(scope="function")
# def page_factory(browser: Browser, base_url, request):
#     def _create_page(use_auth=False, use_auth_empty=False):
#         project_root = os.path.dirname(os.path.abspath(__file__))
#         auth_states_dir = os.path.join(project_root, 'auth_states')
#         os.makedirs(auth_states_dir, exist_ok=True)
#
#         auth_state_path = os.path.join(auth_states_dir, "auth_state.json")
#         auth_state_empty_path = os.path.join(auth_states_dir, "auth_state_empty.json")
#
#         if use_auth:
#             context = browser.new_context(storage_state=auth_state_path)
#         elif use_auth_empty:
#             context = browser.new_context(storage_state=auth_state_empty_path)
#         else:
#             context = browser.new_context()
#
#         page = context.new_page()
#         page.set_viewport_size({"width": 1920, "height": 1080})
#
#         # автоавторизация по ссылке
#         if "https://stage.sprout-store.ru" in base_url or "https://review-site" in base_url:
#             auth_url = base_url.replace("https://", f"https://{AUTH_USERNAME}:{AUTH_PASSWORD}@")
#             page.goto(auth_url)
#             context.storage_state(path=auth_state_path)
#
#         return page, context
#
#     return _create_page


# """Основная фикстура для управления браузером, авторизацией и трассировкой (кастомная фикстура, расширяющая стандартную page)."""
# @pytest.fixture(scope="function")
# def page_fixture(browser: Browser, request, base_url) -> Page:
#
#     # Путь к корню проекта и папке auth_states
#     project_root = os.path.dirname(os.path.abspath(__file__))  # Путь к корню проекта
#     auth_states_dir = os.path.join(project_root, 'auth_states')
#     os.makedirs(auth_states_dir, exist_ok=True)
#
#     page = None
#     trace_path = None
#
#     try:
#         auth_state_path = os.path.join(auth_states_dir, "auth_state.json")
#         auth_state_empty_path = os.path.join(auth_states_dir, "auth_state_empty.json")
#
#         # Получаем метку, чтобы определить, нужен ли storage_state
#         # "auth" используется для авторизации через основной тестовый аккаунт, подходит для большенства задач
#         use_auth = request.node.get_closest_marker("auth")
#         # "auth_empty" используется для специального пустого аккаунта, в котором нет ниодного адреса или получателя
#         # / не создавать адреса или получателей в этом аккаунте!
#         use_auth_empty = request.node.get_closest_marker("auth_empty")
#
#         if use_auth:
#             # Создаём новый контекст с сохранённым состоянием авторизации, если метка присутствует
#             context = browser.new_context(storage_state=auth_state_path)
#         elif use_auth_empty:
#             # Создаём новый контекст с сохранённым состоянием авторизации, если метка присутствует
#             context = browser.new_context(storage_state=auth_state_empty_path)
#         else:
#             # Стандартный контекст без авторизации
#             context = browser.new_context()
#
#         # Создаём новую страницу в контексте
#         page = context.new_page()
#
#         # Если платформа тестовая, автоматически авторизуемся через URL
#         if "https://stage.sprout-store.ru" in base_url or "https://review-site" in base_url:
#             auth_url = base_url.replace("https://", f"https://{AUTH_USERNAME}:{AUTH_PASSWORD}@")
#             page.goto(auth_url)
#             context.storage_state(path=auth_state_path)
#
#         # Задаем размер экрана для браузера
#         page.set_viewport_size({"width": 1920, "height": 1080})
#
#         """Настройка трассировки"""
#         # Получение текущей даты и времени
#         current_time = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
#
#         # Удаляем все символы, которые нельзя использовать в путях Windows
#         safe_name = re.sub(r'[\\/*?:"<>|\[\]]', '_', request.node.name)
#
#         # Формирование имени файла с трассировкой
#         trace_path = os.path.join(
#             os.getcwd(),
#             f'traces/{safe_name}_{current_time}.zip'
#         )
#
#         os.makedirs(os.path.dirname(trace_path), exist_ok=True)
#         page.context.tracing.start(screenshots=True, snapshots=True)
#
#         yield page
#
#     finally:
#         if page is not None and trace_path is not None:
#             # Проверяем, был ли тест успешным
#             if hasattr(request.node, "rep_call") and request.node.rep_call.failed:
#                 # Сохраняем трассировку
#                 page.context.tracing.stop(path=trace_path)
#
#                 # Добавляем трассировку как артефакт в Allure-отчет
#                 allure.attach.file(
#                     trace_path,
#                     name="trace",
#                     attachment_type='application/zip',
#                     extension='.zip')
#
#                 # Добавляем скриншот как артефакт в Allure-отчет
#                 allure.attach(
#                     name="failure_screenshot",
#                     body=page.screenshot(full_page=True),
#                     attachment_type=allure.attachment_type.PNG
#                 )
#
#                 # Добавляем исходный код страницы как артефакт в Allure-отчет
#                 allure.attach(
#                     name="page_source",
#                     body=page.content(),
#                     attachment_type=allure.attachment_type.HTML
#                 )
#             else:
#                 # Если тест успешен, просто останавливаем трассировку без сохранения
#                 page.context.tracing.stop()
#
#             # Закрываем контекст браузера
#             page.context.close()

# === Утилиты === #
# Создаёт дерикторию (если не существует) и возвращает путь к ней (auth_states)
def ensure_auth_states_dir_exists() -> str:
    project_root = os.path.dirname(os.path.abspath(__file__))
    auth_states_dir = os.path.join(project_root, 'auth_states')
    os.makedirs(auth_states_dir, exist_ok=True)
    return auth_states_dir

# Получаем инфу об окружении исходя из указаного URL
# Стенды на своих серверах (new.*, stage.*) — копии прода: ID категорий и аккаунты продовые.
# Старые ID "stage" относятся только к стендам подрядчика.
PROD_DATA_HOSTS = ("new.sprout-store.ru", "stage.sprout-store.ru")


def get_env_from_url(base_url: str) -> str:
    if any(h in base_url for h in PROD_DATA_HOSTS):
        return "prod"
    if any(x in base_url for x in ["stage", "stg", "review-site"]):
        return "stage"
    return "prod"


# HTTP Basic Auth превью-стенда (new.sprout-store.ru): логин/пароль из env PREVIEW_USER / PREVIEW_PASS.
# Передаём через http_credentials, а не в URL — так пароль не попадает в Allure-отчёт и логи,
# а авторизация работает и для XHR/fetch-запросов страницы. origin ограничивает отправку только этим хостом.
PREVIEW_USER = os.getenv("PREVIEW_USER")
PREVIEW_PASS = os.getenv("PREVIEW_PASS")
# Стенды за Basic Auth превью. new.sprout-store.ru — копия прода после переезда, поэтому по данным
# (ID категорий, аккаунты) он "prod" — см. get_env_from_url; здесь только признак превью-доступа.
PREVIEW_HOSTS = ("new.sprout-store",)


def is_preview_host(url: str) -> bool:
    return any(h in url for h in PREVIEW_HOSTS)


def preview_context_kwargs(base_url: str) -> dict:
    if not (PREVIEW_USER and PREVIEW_PASS):
        return {}
    u = urlparse(base_url)
    return {"http_credentials": {
        "username": PREVIEW_USER,
        "password": PREVIEW_PASS,
        "origin": f"{u.scheme}://{u.netloc}",
    }}

# Создает путь к файлу авторизации (storage_state) основываясь на роли и окружении
def build_auth_state_path(role: str, env: str) -> str:
    return os.path.join(ensure_auth_states_dir_exists(), f"auth_{role}_state_{env}.json")

# === ФАБРИКА СТРАНИЦ === #
# Создает кастомный page
def page_factory(
    browser: Browser,
    base_url: str,
    role: str = None,
    use_manual_login: bool = False,
    *,
    on_context_created: Callable[[BrowserContext], None] | None = None,
) -> Page:

    # Определяет окружение
    env = get_env_from_url(base_url)
    context = None

        # Если указана роль создает контекст с нужным storage_state
    if role:
        storage_state_path = build_auth_state_path(role, env)
    
        # Защита от тихого создания «пустого» контекста
        assert os.path.exists(storage_state_path), f"Storage state not found: {storage_state_path}"
        size = os.path.getsize(storage_state_path)
        assert size > 500, f"Storage state too small ({size} bytes): {storage_state_path}"
    
        context = browser.new_context(storage_state=storage_state_path, **preview_context_kwargs(base_url))
    else:
        context = browser.new_context(**preview_context_kwargs(base_url))

    if on_context_created is not None:
        on_context_created(context)

    # Логируем ответы 5xx (метод, URL без query, начало тела) — для диагностики ошибок бэкенда в логах CI
    def _log_5xx(response):
        if response.status >= 500:
            try:
                body = response.text()[:300].replace("\n", " ")
            except Exception:
                body = "<no body>"
            print(f"[HTTP {response.status}] {response.request.method} {response.url.split('?')[0]} :: {body}")
    context.on("response", _log_5xx)

    # 4xx от API и запросы, которые не выполнились вовсе (ERR_FAILED, CORS, обрыв) — тоже в лог CI
    def _log_api_4xx(response):
        if 400 <= response.status < 500 and "/api/" in response.url:
            print(f"[HTTP {response.status}] {response.request.method} {response.url.split('?')[0]}")
    context.on("response", _log_api_4xx)

    def _log_failed(request):
        url = request.url.split("?")[0]

        # Эти запросы намеренно блокируются ниже через context.route(...abort()).
        # Их ERR_FAILED ожидаем и в диагностике они только создают шум.
        ignored_hosts = (
            "code.jivo.ru",
            "jivosite.com",
            ".jivo.ru",
        )

        if any(host in url for host in ignored_hosts):
            return

        print(
            f"[REQUEST FAILED] "
            f"{request.method} {url} :: {request.failure}"
        )
    context.on("requestfailed", _log_failed)

    # Блокируем на уровне КОНТЕКСТА, а не страницы
    context.route("**/*jivo*", lambda route: route.abort())
    context.route("**/jivosite.com/**", lambda route: route.abort())
    context.route("**/*jivosite*", lambda route: route.abort())
    context.route("**/code.jivo.ru/**", lambda route: route.abort())
    context.route("**/*.jivo.ru/**", lambda route: route.abort())

    page = context.new_page()
    page.set_viewport_size({"width": 1920, "height": 1080})
    
    # Для stage была базовая HTTP-авторизация — оставляем как было
    if env == "stage" and not use_manual_login and role:
        user = os.getenv("AUTH_USERNAME")
        pwd = os.getenv("AUTH_PASSWORD")
        auth_url = base_url.replace("https://", f"https://{user}:{pwd}@")
        page.goto(auth_url)
        context.storage_state(path=storage_state_path)  # сохранить актуальное
        return page
    
    # Новое: явная ре-гидратация sessionStorage из localStorage для ролей (prod)
    if role:
        # 1) Открыть базовый домен, чтобы применился origin и localStorage был доступен
        page.goto(base_url, wait_until="domcontentloaded")
    
        # 2) Продублировать creds из localStorage в sessionStorage (если фронт этого требует)
        page.evaluate("""
            () => {
              try {
                const creds = window.localStorage.getItem('creds');
                if (creds) {
                  window.sessionStorage.setItem('creds', creds);
                }
              } catch (e) { /* ignore */ }
            }
        """)
    
        # 3) Перейти на защищённую страницу и дать фронту инициализироваться
        page.goto(f"{base_url}/profile", wait_until="domcontentloaded")
    
    return page




def _dismiss_city_modal(page, timeout: int = 1500):
    """Если есть модалка выбора города — выбирает первый город и сохраняет."""
    title = page.locator(".ant-modal-title:has-text('Выберите свой город')")
    try:
        title.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return  # окна нет — обычный случай

    page.locator(".select-city-modal-list-item").first.click()
    save = page.locator(".ant-modal-footer button:has-text('Сохранить')")
    expect(save).to_be_enabled(timeout=3000)
    save.click()
    title.wait_for(state="hidden", timeout=5000)

# === ЕДИНАЯ ФИКСТУРА С ТРАССИРОВКОЙ === #
@pytest.fixture()
def page_fixture(browser: Browser, request, base_url):
    contexts: dict[BrowserContext, Path | None] = {}
    # Playwright traces include DOM and can contain credentials. Never write/attach
    # raw traces in CI, where Allure results are uploaded and may be public.
    trace_locally = not (os.getenv("CI") or os.getenv("GITHUB_ACTIONS"))

    def track_context(context: BrowserContext):
        # Register close before any operation that might fail during setup.
        contexts[context] = None
        if not trace_locally:
            return

        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", request.node.name)[:80]
        trace_dir = Path.cwd() / "traces"
        trace_dir.mkdir(exist_ok=True)
        suffix = uuid4().hex  # Unique across reruns, processes and multiple pages per test.
        trace_path = trace_dir / f"{safe_name}_{suffix}.zip"
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
        contexts[context] = trace_path

    def create_page(role: str = None, use_manual_login: bool = False):
        page = page_factory(browser, base_url, role, use_manual_login, on_context_created=track_context)
        _dismiss_city_modal(page)
        return page

    try:
        yield create_page
    finally:
        failed = any(
            report is not None and report.failed
            for report in (getattr(request.node, "rep_setup", None), getattr(request.node, "rep_call", None))
        )
        errors = []

        def finish(operation, *args, **kwargs):
            try:
                operation(*args, **kwargs)
            except Exception as error:
                # A fixture teardown error is reported alongside the original test failure.
                # Continue to save and close the remaining contexts.
                errors.append(error)

        def attach_failure_screenshot(context):
            page = next((p for p in context.pages if not p.is_closed()), None)
            if page is not None:
                allure.attach(name="failure_screenshot", body=page.screenshot(full_page=True),
                              attachment_type=allure.attachment_type.PNG)

        for context, trace_path in contexts.items():
            try:
                if trace_path is not None:
                    finish(context.tracing.stop, path=trace_path)
                if failed:
                    finish(attach_failure_screenshot, context)
            finally:
                finish(context.close)

        if errors:
            raise ExceptionGroup("Ошибки при сохранении трассировки или закрытии тестовых контекстов", errors)


# === Авторизация всех ролей один раз за сессию === #
@pytest.fixture(scope="session")
def autorization_fixture(browser: Browser, base_url):
    env = get_env_from_url(base_url)

    print(f"[DEBUG] BASE_URL: {base_url}")

    # Очищаем папку auth_states перед созданием файлов
    auth_dir = ensure_auth_states_dir_exists()
    for f in os.listdir(auth_dir):
        os.remove(os.path.join(auth_dir, f))
    print(f"[DEBUG] Очищено: {auth_dir}")

    role_to_auth_method = {
        "buyer_admin": "admin_buyer_authorize",
        "seller_admin": "admin_seller_authorize",
        "purchaser": "purchaser_authorize",
        "contract_manager": "contract_manager_authorize",
        "buyer_user": "test_buyer_for_admin_role_authorize"
    }

    for role, auth_method in role_to_auth_method.items():
        storage_path = build_auth_state_path(role, env)
        context = browser.new_context(**preview_context_kwargs(base_url))
        page = context.new_page()
        auth_page = AutorizationPage(page)

        print(f"[DEBUG] Авторизация роли: {role}")
        auth_page.open(base_url)
        getattr(auth_page, auth_method)()

                # Ждём перехода на /profile
        try:
            page.wait_for_url("**/profile", timeout=15000)
            print(f"[DEBUG] {role} перешёл на страницу настроек")
        except:
            print(f"[WARN] {role} не перешёл на /profile в течение 15 секунд")

        # Ждём появления localStorage.creds
        try:
            page.wait_for_function(
                "() => window.localStorage.getItem('creds') !== null",
                timeout=5000
            )
            print(f"[DEBUG] {role} localStorage.creds найден")
        except:
            print(f"[WARN] {role} localStorage.creds не найден")

        # Сохраняем скриншот и URL после логина
        screenshot_path = os.path.join(auth_dir, f"{role}_after_login.png")
        page.screenshot(path=screenshot_path, full_page=True)
        allure.attach.file(screenshot_path, name=f"{role} after login", attachment_type=allure.attachment_type.PNG)
        print(f"[DEBUG] {role} URL после логина: {page.url}")

        # Сохраняем storage_state
        context.storage_state(path=storage_path)
        size = os.path.getsize(storage_path)
        with open(storage_path, encoding="utf-8") as f:
            state = json.load(f)
            origins = [o["origin"] for o in state.get("origins", [])]
            print(f"[DEBUG] {role} origins: {origins}")
            assert any("sprout-store.ru" in o for o in origins), f"No sprout-store.ru origin in storage_state for {role}"
        has_creds = False
        for origin in state.get("origins", []):
            if "sprout-store.ru" in origin.get("origin", ""):
                for ls in origin.get("localStorage", []):
                    if ls["name"] == "creds" and ls["value"]:
                        has_creds = True
                        break
        assert has_creds, f"No localStorage.creds found in storage_state for {role}"
        print(f"[DEBUG] {role} state size: {size} bytes")

        # Читаем и печатаем origin и срок жизни токена
        try:
            with open(storage_path, encoding="utf-8") as f:
                state = json.load(f)
            origins = [o["origin"] for o in state.get("origins", [])]
            print(f"[DEBUG] {role} origins: {origins}")

            for origin in state.get("origins", []):
                for ls in origin.get("localStorage", []):
                    if ls["name"] == "creds":
                        creds = json.loads(ls["value"])
                        exp = creds["access"]["expiredAt"]
                        print(f"[DEBUG] {role} access token expires at: {datetime.datetime.fromtimestamp(exp)}")
        except Exception as e:
            print(f"[DEBUG] Ошибка чтения state для {role}: {e}")

        context.close()

@pytest.fixture
def delete_user_fixture(base_url, page_fixture):
    """Фикстура для удаления пользователя после теста, если он был создан, но не удалён вручную."""

    state = {
        "user_created": False,
        "user_deleted": False
    }

    def mark_user_created():
        state["user_created"] = True
        print("=== USER CREATED ===")
        allure.attach("Пользователь создан", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_user_deleted():
        state["user_deleted"] = True
        print("=== USER DELETED MANUALLY ===")
        allure.attach("Пользователь удалён вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_user_created, mark_user_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["user_created"] and not state["user_deleted"]:
        try:
            with allure.step("Удаляю пользователя в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                home_page = HomePage(admin_page)

                # Логин, затем сразу список пользователей. Раньше вызывался несуществующий
                # UsersSettingsPage.click_users_button() -> AttributeError гасился except’ом и пользователь не удалялся.
                # Удаляем по email, а не первую строку таблицы, чтобы не задеть чужого пользователя.
                authorization_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                settings_account_page.open(base_url)
                deleted = settings_account_page.delete_user_by_email(os.getenv("TESTMAIL_ADRESS_"))
                print(f"=== TEARDOWN delete_user_by_email: {deleted} ===")

                print("=== USER DELETED IN TEARDOWN ===")
                allure.attach("Пользователь удалён в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении пользователя", allure.attachment_type.TEXT)

@pytest.fixture
def delete_legal_entity_fixture(base_url, page_fixture):
    """Фикстура для удаления юр лица после теста, если он был создан, но не удалён вручную."""

    state = {
        "legal_entity_created": False,
        "legal_entity_deleted": False
    }

    def mark_legal_entity_created():
        state["legal_entity_created"] = True
        print("=== legal_entity CREATED ===")
        allure.attach("Юр лицо создано", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_legal_entity_deleted():
        state["legal_entity_deleted"] = True
        print("=== legal_entity DELETED MANUALLY ===")
        allure.attach("Юр лицо удалёно вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_legal_entity_created, mark_legal_entity_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["legal_entity_created"] and not state["legal_entity_deleted"]:
        try:
            with allure.step("Удаляю Юр лицо в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                general_settings_page = GeneralSettingsPage(admin_page)
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                home_page = HomePage(admin_page)
                entities_page = LegalEntitiesPage(admin_page)

                settings_account_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                home_page.click_settings_button()
                general_settings_page.click_legal_antities_button()
                entities_page.delete_autotest_legal_entity(base_url)

                print("=== legal_entity DELETED IN TEARDOWN ===")
                allure.attach("Юр лицо удалёно в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении Юр лица", allure.attachment_type.TEXT)


@pytest.fixture
def delete_subdivision_fixture(base_url, page_fixture):
    """Фикстура для удаления подразделения после теста, если он был создан, но не удалён вручную."""

    state = {
        "subdivision_created": False,
        "subdivision_deleted": False
    }

    def mark_subdivision_created():
        state["subdivision_created"] = True
        print("=== subdivision CREATED ===")
        allure.attach("Подразделение создано", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_subdivision_deleted():
        state["subdivision_deleted"] = True
        print("=== subdivision DELETED MANUALLY ===")
        allure.attach("Подразделение удалёно вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_subdivision_created, mark_subdivision_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["subdivision_created"] and not state["subdivision_deleted"]:
        try:
            with allure.step("Удаляю подразделение в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                general_settings_page = GeneralSettingsPage(admin_page)
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                home_page = HomePage(admin_page)
                subdivisions_page = SubdivisionsSettingsPage(admin_page)

                settings_account_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                # home_page.click_settings_button()
                # general_settings_page.click_legal_antities_button()
                subdivisions_page.delete_subdivision(base_url)

                print("=== subdivision DELETED IN TEARDOWN ===")
                allure.attach("Подразделение удалёно в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении подразделения", allure.attachment_type.TEXT)

@pytest.fixture
def delete_child_subdivision_fixture(base_url, page_fixture):
    """Фикстура для удаления подразделения после теста, если он был создан, но не удалён вручную."""

    state = {
        "subdivision_created": False,
        "subdivision_deleted": False
    }

    def mark_subdivision_created(new_name):
        state["subdivision_created"] = True
        state['subdivision_name'] = new_name
        print("=== subdivision CREATED ===")
        allure.attach("Подразделение создано", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_subdivision_deleted():
        state["subdivision_deleted"] = True
        print("=== subdivision DELETED MANUALLY ===")
        allure.attach("Подразделение удалёно вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_subdivision_created, mark_subdivision_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["subdivision_created"] and not state["subdivision_deleted"]:
        try:
            with allure.step("Удаляю подразделение в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                general_settings_page = GeneralSettingsPage(admin_page)
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                home_page = HomePage(admin_page)
                subdivisions_page = SubdivisionsSettingsPage(admin_page)

                settings_account_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                # home_page.click_settings_button()
                # general_settings_page.click_legal_antities_button()
                new_name = state["subdivision_name"]
                subdivisions_page.delete_child_subdivision(base_url, new_name)

                print("=== subdivision DELETED IN TEARDOWN ===")
                allure.attach("Подразделение удалёно в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении подразделения", allure.attachment_type.TEXT)

@pytest.fixture
def unbind_user_fixture(base_url, page_fixture):
    """Фикстура для удаления пользователя после теста, если он был создан, но не удалён вручную."""

    state = {
        "user_created": False,
        "user_deleted": False
    }

    def mark_user_created():
        state["user_created"] = True
        print("=== user CREATED ===")
        allure.attach("Пользователь создан", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_user_deleted():
        state["user_deleted"] = True
        print("=== user DELETED MANUALLY ===")
        allure.attach("Пользователь удалён вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_user_created, mark_user_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["user_created"] and not state["user_deleted"]:
        try:
            with allure.step("Удаляю подразделение в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                subdivisions_page = SubdivisionsSettingsPage(admin_page)
                users_page = SubdivisionUsersPage(admin_page)
                user_card = SubdivisionUserCard(admin_page)

                settings_account_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                subdivisions_page.open(base_url)
                subdivisions_page.click_subdivision_list_button()
                subdivisions_page.open_subdivision(0)
                subdivisions_page.click_users_tab()

                initial_count = users_page.get_user_cards().count()

                users_page.open_user_card(0)

                with allure.step("Проверяю, что карточка отображается"):
                    assert admin_page.locator(SubdivisionUserCard.MODAL).is_visible()

                with allure.step("Отвязываю пользователя"):
                    user_card.click_unbind()

                with allure.step("Проверяю, что пользователь отвязан"):
                    admin_page.wait_for_timeout(2000)
                    new_count = users_page.get_user_cards().count()
                    assert new_count < initial_count

                print("=== user DELETED IN TEARDOWN ===")
                allure.attach("Пользователь удалён в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении пользователя", allure.attachment_type.TEXT)

@pytest.fixture
def delete_adress_fixture(base_url, page_fixture):
    """Фикстура для удаления адреса после теста, если он был создан, но не удалён вручную."""

    state = {
        "adress_created": False,
        "adress_deleted": False
    }

    def mark_adress_created():
        state["adress_created"] = True
        print("=== adress CREATED ===")
        allure.attach("Пользователь создан", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    def mark_adress_deleted():
        state["adress_deleted"] = True
        print("=== adress DELETED MANUALLY ===")
        allure.attach("Пользователь удалён вручную", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    yield mark_adress_created, mark_adress_deleted

    print("=== TEARDOWN STARTED ===")
    allure.attach("Teardown начался", name="DEBUG", attachment_type=allure.attachment_type.TEXT)

    if state["adress_created"] and not state["adress_deleted"]:
        try:
            with allure.step("Удаляю адрес в teardown"):
                # Создаём новый контекст страницы
                admin_page = page_fixture()
                authorization_page = AutorizationPage(admin_page)
                settings_account_page = UsersSettingsPage(admin_page)
                subdivisions_page = SubdivisionsSettingsPage(admin_page)
                addresses_page = SubdivisionAddressesPage(admin_page)


                settings_account_page.open(base_url)
                authorization_page.admin_buyer_authorize()
                settings_account_page.open(base_url)
                # subdivisions_page.click_subdivision_list_button()
                # subdivisions_page.open_subdivision(0)
                subdivisions_page.click_addresses_tab()

                old_adress_count = addresses_page.get_address_cards().count()

                with allure.step("Открываю меню и выбираю Удалить"):
                    addresses_page.hover_address_action_menu(0)
                    addresses_page.click_delete_option()

                with allure.step("Проверяю, что окно подтверждения удаления открыто"):
                    assert admin_page.locator("text=Вы уверены").is_visible()

                with allure.step("Подтверждаю удаление"):
                    addresses_page.confirm_delete()

                new_adress_count = addresses_page.get_address_cards().count()
                assert old_adress_count > new_adress_count

                print("=== user DELETED IN TEARDOWN ===")
                allure.attach("Адрес удалён в teardown", name="DEBUG",
                              attachment_type=allure.attachment_type.TEXT)

        except Exception as e:
            print(f"=== TEARDOWN CRASHED: {e} ===")
            allure.attach(str(e), "Ошибка в teardown при удалении адреса", allure.attachment_type.TEXT)


"""Добавляет опции"""
def pytest_addoption(parser):
    # Добавляет опцию --url для выбора окружения
    parser.addoption("--url", default="https://sprout-store.ru")
    # Позволяет принудительно запуститься без прокси
    parser.addoption("--no-proxy", action="store_true", default=False,
                     help="Запустить браузер без прокси, даже если он задан в .env")

"""Возвращает базовый URL из параметров командной строки через --url"""
@pytest.fixture(scope="session")
def base_url(request):
    url = request.config.getoption('--url')
    return url

"""Хук для фильтрации отчётов Allure (Перехватывает результат и выводит метку rerun в отчет, если тест был перезапущен)"""
@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    # Добавляем информацию о результате теста в запрос
    setattr(item, "rep_" + report.when, report)
    # Добавляем метку "Test Rerun" для перезапущенных тестов
    if report.outcome == "failed" and item.get_closest_marker("rerun"):
        allure.dynamic.label("rerun", "Test Rerun")

# @pytest.fixture(scope="session", autouse=True)
# def autorization_fixture(browser: Browser, base_url):
#
#     # Путь к auth_states
#     project_root = os.path.dirname(os.path.abspath(__file__))
#     auth_states_dir = os.path.join(project_root, 'auth_states')
#     os.makedirs(auth_states_dir, exist_ok=True)
#     auth_buyer_admin_state_path = os.path.join(auth_states_dir, "auth_buyer_admin_state_prod.json")
#     auth_seller_admin_state_path = os.path.join(auth_states_dir, "auth_seller_admin_state_prod.json")
#     auth_purchaser_state_path = os.path.join(auth_states_dir, "auth_purchaser_state_prod.json")
#     auth_contract_manager_state_path = os.path.join(auth_states_dir, "auth_contract_manager_state_prod.json")
#
#     # Записываем куки авторизации в json для админа покупателя
#     buyer_admin_context = browser.new_context()
#     buyer_admin_page = buyer_admin_context.new_page()
#     buyer_admin_autorization_page = AutorizationPage(buyer_admin_page)
#
#     buyer_admin_autorization_page.open(base_url)
#     buyer_admin_autorization_page.admin_buyer_authorize()
#     buyer_admin_page.context.storage_state(path=auth_buyer_admin_state_path)
#     buyer_admin_context.close()
#
#     # Записываем куки авторизации в json для админа продавца
#     seller_admin_context = browser.new_context()
#     seller_admin_page = seller_admin_context.new_page()
#     seller_admin_autorization_page = AutorizationPage(seller_admin_page)
#
#     seller_admin_autorization_page.open(base_url)
#     seller_admin_autorization_page.admin_seller_authorize() #TODO здесь либо другой метод авторозации, специально для продавца, либо какаято параметризация для метода авторизации
#     seller_admin_page.context.storage_state(path=auth_seller_admin_state_path)
#     seller_admin_context.close()
#
#     # Записываем куки авторизации в json для Закупщика
#     purchaser_context = browser.new_context()
#     purchaser_page = purchaser_context.new_page()
#     purchaser_autorization_page = AutorizationPage(purchaser_page)
#
#     purchaser_autorization_page.open(base_url)
#     purchaser_autorization_page.purchaser_authorize() #TODO здесь либо другой метод авторозации, специально для продавца, либо какаято параметризация для метода авторизации
#     purchaser_page.context.storage_state(path=auth_purchaser_state_path)
#     purchaser_context.close()
#
#     # Записываем куки авторизации в json для менеджера контракта
#     contract_manager_context = browser.new_context()
#     contract_manager_page = contract_manager_context.new_page()
#     contract_manager_autorization_page = AutorizationPage(contract_manager_page)
#
#     contract_manager_autorization_page.open(base_url)
#     contract_manager_autorization_page.contract_manager_authorize() #TODO здесь либо другой метод авторозации, специально для продавца, либо какаято параметризация для метода авторизации
#     contract_manager_page.context.storage_state(path=auth_contract_manager_state_path)
#     contract_manager_context.close()

# Фикстура для ручного дебага(не закрывает контекст автоматически)
@pytest.fixture
def manual_page_factory(browser: Browser, base_url: str):
    def create_manual_page(role: str = None, use_manual_login: bool = False):
        page = page_factory(browser, base_url, role, use_manual_login)
        page.context.tracing.start(screenshots=True, snapshots=True)
        return page
    return create_manual_page

"""Это фикстура для получения данных из системного буфера обмена (clipboard) тестовой машины после нажатия “копировать”"""
@pytest.fixture
def clipboard_getter():
    return lambda : pyperclip.paste()

@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {
        **browser_context_args,
        "permissions": ["clipboard-read", "clipboard-write"]
    }


PROD_HOSTS = ("sprout-store.ru", "www.sprout-store.ru")


def pytest_collection_modifyitems(config, items):
    """На проде пропускаются тесты с маркерами:
    - stage_only — создают заказы и т. п., недопустимые на проде;
    - until_release("...") — проверяют исправление или задачу, которые есть на стейдже, но ещё не выпущены на прод.
      После выпуска на прод маркер снять.
    """
    from urllib.parse import urlparse
    host = urlparse(config.getoption("--url")).hostname or ""
    if host not in PROD_HOSTS:
        return
    stage_only = pytest.mark.skip(reason="stage_only: на проде не запускается — тест создаёт данные, недопустимые на проде")
    for item in items:
        if "stage_only" in item.keywords:
            item.add_marker(stage_only)
            continue
        mark = item.get_closest_marker("until_release")
        if mark:
            what = mark.args[0] if mark.args else "исправление"
            item.add_marker(pytest.mark.skip(reason=f"until_release: {what} ещё не выпущено на прод — снять маркер после выпуска"))
