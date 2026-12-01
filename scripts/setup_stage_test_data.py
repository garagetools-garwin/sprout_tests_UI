"""
Восстановление тестовых данных стейджа после обновления базы дампом прода.

Создаёт (или проверяет, что уже есть):
  1. testgarwin_yur+garwin  — самозарегистрированный покупатель «Покупатель ГАРВИН ДЛЯ АВТОТЕСТОВ»
                              (видит каталог ГАРВИН через шаблон 68);
  2. testgarwin_yur+buyer2  — администратор второй компании «Покупатель 2 ДЛЯ АВТОТЕСТОВ»,
                              аккаунт переводится в обычный (is_self_registered = false);
  3. договор «Покупатель 2» с «Продавец ДЛЯ АВТОТЕСТОВ» — создаёт суперадмин вручную, скрипт ждёт;
  4. в «Покупатель 2»: «Подразделение 2 (автотест)», юрлицо (ИНН 0000000101, регион 00 — несуществующий),
     адрес в Апатитах, сотрудник без ролей testgarwin_yur+b2emp;
  5. заказ «в работе» и активная корзина «Покупатель 2» — для тестов S01/S02.

Каждый шаг сначала проверяет состояние в БД и пропускается, если уже сделан.
Пароли генерируются и записываются в .env (BUYER2_*, BUYER2_EMPLOYEE_*, GARWIN_BUYER_*), на экран не выводятся.

Нужно:
  - ssh-доступ `sprout-stage` с `sudo -n docker` (коды SMS берутся из лога api, SQL — через psql в контейнере);
  - туннель к Mailpit: ssh -N -L 8025:localhost:8025 sprout-stage (коды и приглашения из писем).

Запуск:  .venv/Scripts/python.exe scripts/setup_stage_test_data.py
Только проверить, что есть:  ... --check
"""
import argparse
import json
import re
import secrets
import string
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

import requests

BASE = "https://stage.sprout-store.ru"
SSH_HOST = "sprout-stage"
MAILPIT = "http://localhost:8025"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEVICE_ID = str(uuid.uuid4())

SELLER_NAME = "Продавец ДЛЯ АВТОТЕСТОВ"
GARWIN = dict(phone="79000000102", email="testgarwin_yur+garwin@mail.ru", account="Покупатель ГАРВИН ДЛЯ АВТОТЕСТОВ",
              first="ПокупательГарвин", env="GARWIN_BUYER")
BUYER2 = dict(phone="79000000101", email="testgarwin_yur+buyer2@mail.ru", account="Покупатель 2 ДЛЯ АВТОТЕСТОВ",
              first="Покупатель2", env="BUYER2")
EMPLOYEE = dict(email="testgarwin_yur+b2emp@mail.ru", first="Сотрудник2", env="BUYER2_EMPLOYEE")
SUBDIVISION2 = "Подразделение 2 (автотест)"
LEGAL = dict(name="ООО «Покупатель 2» (автотест)", inn="0000000101", kpp="000000001", isVatPayer=True)
ADDRESS = dict(name="Мурманская обл, г Апатиты, ул Ленина, д 1", city="Апатиты", postalCode="184209")
CITY_FOR_USERS = "Апатиты"


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- инфраструктура
def ssh(cmd: str, stdin: str | None = None) -> str:
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST, cmd], input=stdin, capture_output=True, text=True,
                       encoding="utf-8", timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"ssh: {r.stderr.strip()[:300]}")
    return r.stdout


def sql(query: str) -> list[list[str]]:
    out = ssh('sudo -n docker exec -i sprout-postgres-1 sh -c \'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F "\t" -v ON_ERROR_STOP=1\'',
              stdin=query)
    return [line.split("\t") for line in out.splitlines() if line.strip()]


def sql_one(query: str):
    rows = sql(query)
    return rows[0] if rows else None


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def stage_now() -> str:
    return ssh("date -u +%Y-%m-%dT%H:%M:%SZ").strip()


def sms_code(phone: str, since: str) -> str:
    for _ in range(30):
        out = ssh(f"sudo -n docker logs --since {since} sprout-api-1 2>&1 | grep -F '[DEV] SMS to {phone}' | tail -1")
        m = re.search(r"Ваш код: (\d{4,6})", out)
        if m:
            return m.group(1)
        time.sleep(3)
    raise RuntimeError(f"Код SMS для {phone} не найден в логе api")


def mailpit(path: str):
    with requests.get(MAILPIT + path, timeout=10) as r:
        r.raise_for_status()
        return r.json()


def mail_text(email: str, after: str, pattern: str) -> str:
    query = urllib.parse.quote(f'to:"{email}"')
    for _ in range(40):
        for m in mailpit(f"/api/v1/search?query={query}&limit=5").get("messages", []):
            if m["Created"] >= after:
                body = mailpit(f"/api/v1/message/{m['ID']}")
                text = (body.get("Text") or "") + " " + (body.get("HTML") or "")
                found = re.search(pattern, text.replace("&#x3D;", "=").replace("&amp;", "&"))
                if found:
                    return found.group(1) if found.groups() else found.group(0)
        time.sleep(2)
    raise RuntimeError(f"Письмо для {email} не пришло в Mailpit (туннель на 8025 поднят?)")


def new_password() -> str:
    return "Aa1!" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(14))


def env_get(key: str):
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip()
    return None


def env_set(key: str, value: str):
    """Заменяет или добавляет строку KEY=value в .env, не трогая остальные строки и их переводы строк."""
    data = ENV_FILE.read_bytes() if ENV_FILE.exists() else b""
    line = f"{key}={value}".encode("ascii")
    pattern = re.compile(rb"^" + re.escape(key.encode()) + rb"=.*$", re.M)
    if pattern.search(data):
        data = pattern.sub(lambda _: line, data, count=1)
    else:
        data = data.rstrip(b"\r\n") + b"\r\n" + line + b"\r\n"
    ENV_FILE.write_bytes(data)


# ---------------------------------------------------------------- API
class Api:
    def __init__(self):
        self.s = requests.Session()
        self.user = None

    def _auth(self, resp):
        resp.raise_for_status()
        body = resp.json()
        token = body.get("accessToken") or (body.get("access") or {}).get("token") or body.get("token")
        if not token:
            raise RuntimeError(f"В ответе входа нет токена: {list(body)}")
        self.s.headers["Authorization"] = f"Bearer {token}"
        self.user = body.get("user") or body

    def login(self, email: str, password: str):
        self._auth(self.s.post(f"{BASE}/api/auth", json={"email": email, "password": password,
                                                          "clientType": "web", "deviceId": DEVICE_ID}, timeout=60))

    def login_phone(self, phone: str):
        """Вход по SMS. На стейдже отправка отвечает 500 (неверный SMS_RU_API_ID), но код создаётся и пишется в лог."""
        for attempt in range(3):
            since = stage_now()
            r = self.s.post(f"{BASE}/api/auth/otp/phone/send", json={"phone": phone, "isRegistration": True}, timeout=60)
            wait = re.search(r"Подождите (\d+)", r.text)
            if r.status_code == 400 and wait:
                log(f"   ограничение частоты отправки кода, жду {int(wait.group(1)) + 3} с")
                time.sleep(int(wait.group(1)) + 3)
                continue
            if r.status_code not in (200, 201, 204, 500):
                raise RuntimeError(f"otp/phone/send: {r.status_code} {r.text[:200]}")
            break
        code = sms_code(phone, since)
        self._auth(self.s.post(f"{BASE}/api/auth/otp/phone/verify",
                               json={"phone": phone, "code": code, "clientType": "web", "deviceId": DEVICE_ID}, timeout=300))

    def call(self, method: str, path: str, ok=(200, 201, 204), **kw):
        r = self.s.request(method, f"{BASE}/api/{path}", timeout=300, **kw)
        if r.status_code not in ok:
            raise RuntimeError(f"{method} /api/{path}: {r.status_code} {r.text[:300]}")
        try:
            return r.json()
        except ValueError:
            return None


# ---------------------------------------------------------------- шаги
def user_row(email: str):
    return sql_one(f"select u.id, u.account_id, u.status, a.self_registration_step, a.is_self_registered "
                   f"from users u left join accounts a on a.id = u.account_id "
                   f"where u.email = {q(email)} and u.deleted_at is null")


def city_id(name: str) -> int:
    row = sql_one(f"select id from cities where name = {q(name)} and deleted_at is null order by id limit 1")
    if not row:
        raise RuntimeError(f"Город «{name}» не найден в cities")
    return int(row[0])


def set_password(api: Api, email: str, env_prefix: str):
    after = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 5))
    for _ in range(3):
        r = api.s.post(f"{BASE}/api/user/password/email/send-code", timeout=60)
        wait = re.search(r"Подождите (\d+)", r.text)
        if r.status_code == 400 and wait:
            time.sleep(int(wait.group(1)) + 3)
            continue
        if r.status_code not in (200, 201, 204):
            raise RuntimeError(f"send-code: {r.status_code} {r.text[:200]}")
        break
    code = mail_text(email, after, r"\b(\d{6})\b")
    pw = new_password()
    api.call("PATCH", "user/password/email/change", json={"code": code, "newPassword": pw})
    env_set(f"{env_prefix}_EMAIL", email)
    env_set(f"{env_prefix}_PASSWORD", pw)
    log(f"   пароль задан и записан в .env ({env_prefix}_PASSWORD)")


def ensure_password_login(email: str, env_prefix: str) -> Api | None:
    pw = env_get(f"{env_prefix}_PASSWORD")
    if env_get(f"{env_prefix}_EMAIL") == email and pw:
        api = Api()
        try:
            api.login(email, pw)
            return api
        except requests.HTTPError:
            log("   пароль из .env не подходит — задам новый")
    return None


def ensure_self_registered(cfg: dict) -> Api:
    log(f"• {cfg['email']} — {cfg['account']}")
    row = user_row(cfg["email"])
    if row:
        api = ensure_password_login(cfg["email"], cfg["env"])
        if api:
            log("   уже есть, вход по паролю из .env работает")
            return api
        api = Api()
        api.login_phone(cfg["phone"])
    else:
        api = Api()
        api.login_phone(cfg["phone"])
        step = (api.call("GET", "self-registration/step") or {}).get("step")
        log(f"   зарегистрирован по телефону {cfg['phone']}, шаг: {step}")
        if step == "profile":
            api.call("PATCH", "self-registration/profile", json={"accountName": cfg["account"], "lastName": "Автотест",
                                                                 "firstName": cfg["first"], "email": cfg["email"]})
            step = "legals"
        if step == "legals":
            api.call("PATCH", "self-registration/legals")
            step = "addresses"
        if step == "addresses":
            api.call("PATCH", "self-registration/addresses")
        log("   профиль заполнен, юрлица и адреса пропущены")
    uid = int(user_row(cfg["email"])[0])
    api.call("PATCH", "user", json={"id": uid, "cityId": city_id(CITY_FOR_USERS)})
    set_password(api, cfg["email"], cfg["env"])
    return api


def ensure_regular(account_name: str):
    row = sql_one(f"select id, is_self_registered from accounts where name = {q(account_name)} and deleted_at is null")
    if row and row[1] == "t":
        sql(f"update accounts set is_self_registered = false where id = {row[0]}")
        log(f"   аккаунт {row[0]} переведён в обычный (is_self_registered = false)")
    return int(row[0])


def wait_contract(buyer_id: int, seller_id: int):
    row = sql_one(f"select id from contracts where buyer_id = {buyer_id} and seller_id = {seller_id} and deleted_at is null")
    if not row:
        log(f"\n   НУЖНО ДЕЙСТВИЕ: под суперадмином создайте договор: продавец «{SELLER_NAME}» (id {seller_id}), "
            f"покупатель «{BUYER2['account']}» (id {buyer_id}).")
        input("   Создали? Нажмите Enter... ")
        row = sql_one(f"select id from contracts where buyer_id = {buyer_id} and seller_id = {seller_id} and deleted_at is null")
        if not row:
            raise RuntimeError("Договор не найден")
    log(f"   договор {row[0]}; жду расчёта доступности товаров (на HDD стейджа ~10 мин)")
    for _ in range(120):
        n = sql_one(f"select count(*) from good_buyers where buyer_id = {buyer_id} and seller_id = {seller_id} and is_available")
        if n and int(n[0]) > 0:
            log(f"   доступно товаров: {n[0]}")
            return int(row[0])
        time.sleep(20)
    raise RuntimeError("Доступность по договору не посчиталась за 40 минут")


def ensure_buyer2_data(api: Api, account_id: int, seller_id: int):
    uid = int(user_row(BUYER2["email"])[0])
    main_sub = sql_one(f"select id from subdivisions where account_id = {account_id} and name = {q(BUYER2['account'])} and deleted_at is null")
    main_sub = int(main_sub[0])
    sub2 = sql_one(f"select id from subdivisions where account_id = {account_id} and name = {q(SUBDIVISION2)} and deleted_at is null")
    if not sub2:
        sub2 = [api.call("POST", "subdivision", json={"name": SUBDIVISION2})["id"]]
        log(f"   создано «{SUBDIVISION2}»")
    legal = sql_one(f"select id from legals where account_id = {account_id} and inn = {q(LEGAL['inn'])} and deleted_at is null")
    if not legal:
        legal = [api.call("POST", "legal", json=LEGAL)["id"]]
        log(f"   создано юрлицо ИНН {LEGAL['inn']}")
    addr = sql_one(f"select id from addresses where account_id = {account_id} and name = {q(ADDRESS['name'])} and deleted_at is null")
    if not addr:
        addr = [api.call("POST", "address", json={"name": ADDRESS["name"], "cityId": city_id(ADDRESS["city"]),
                                                   "postalCode": ADDRESS["postalCode"]})["id"]]
        log("   создан адрес")
    linked = sql_one(f"select 1 from address_subdivisions where address_id = {addr[0]} and subdivision_id = {main_sub}")
    if not linked:
        api.call("POST", "address/subdivision/add", json={"subdivisionId": main_sub, "addressId": int(addr[0])})
    return uid, main_sub, int(legal[0]), int(addr[0])


def ensure_employee(admin: Api, account_id: int, main_sub: int):
    log(f"• {EMPLOYEE['email']} — сотрудник без ролей")
    row = user_row(EMPLOYEE["email"])
    if not row:
        admin.call("POST", "invitation", json={"email": EMPLOYEE["email"], "lastName": "Автотест", "firstName": EMPLOYEE["first"]})
        row = user_row(EMPLOYEE["email"])
        log("   приглашение отправлено")
    if row[2] != "active":
        after = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 3600))
        hash_ = mail_text(EMPLOYEE["email"], after, r"/activation\?hash=([A-Za-z0-9\-_]+)")
        pw = new_password()
        Api().call("PATCH", "invitation/activate", json={"hash": hash_, "password": pw, "firstName": EMPLOYEE["first"],
                                                         "lastName": "Автотест", "isTosAccepted": True})
        env_set(f"{EMPLOYEE['env']}_EMAIL", EMPLOYEE["email"])
        env_set(f"{EMPLOYEE['env']}_PASSWORD", pw)
        log("   приглашение активировано, пароль записан в .env")
    elif not ensure_password_login(EMPLOYEE["email"], EMPLOYEE["env"]):
        raise RuntimeError("Сотрудник активен, но пароля в .env нет — задайте вручную через «Забыли пароль?»")
    emp_id = int(user_row(EMPLOYEE["email"])[0])
    if not sql_one(f"select 1 from users_subdivisions where user_id = {emp_id} and subdivision_id = {main_sub}"):
        admin.call("PATCH", "user/add-subdivision", json={"userId": emp_id, "subdivisionId": main_sub})
        log("   сотрудник добавлен в основное подразделение")
    emp = Api()
    emp.login(EMPLOYEE["email"], env_get(f"{EMPLOYEE['env']}_PASSWORD"))
    emp.call("PATCH", "user", json={"id": emp_id, "cityId": city_id(CITY_FOR_USERS)})


def ensure_order_and_basket(api: Api, uid: int, account_id: int, seller_id: int, main_sub: int, legal_id: int, addr_id: int):
    good = sql_one(f"select gb.good_id from good_buyers gb join goods g on g.id = gb.good_id "
                   f"where gb.buyer_id = {account_id} and gb.seller_id = {seller_id} and gb.is_available "
                   f"and g.is_in_last_feed and g.deleted_at is null and g.price > 0 order by (gb.good_id = 101113) desc, gb.good_id limit 1")
    good_id = int(good[0])
    open_orders = sql_one(f"select count(*) from requests where account_id = {account_id} and status not in ('cancelled', 'delivered') and deleted_at is null")
    basket_id = api.call("GET", f"user/{uid}")["basketId"]
    if not open_orders or int(open_orders[0]) == 0:
        api.call("PATCH", "basket", json={"id": basket_id, "subdivisionId": main_sub, "legalId": legal_id, "addressId": addr_id,
                                          "goods": [{"goodId": good_id, "count": 1}]})
        api.call("POST", "basket/request", json={"goods": [{"goodId": good_id, "count": 1}]})
        log(f"   оформлен заказ (товар {good_id})")
        basket_id = api.call("GET", f"user/{uid}")["basketId"]
    basket = api.call("GET", f"basket/{basket_id}")
    if not basket.get("goods"):
        api.call("PATCH", "basket", json={"id": basket_id, "subdivisionId": main_sub, "legalId": legal_id, "addressId": addr_id,
                                          "goods": [{"goodId": good_id, "count": 1}]})
        log(f"   активная корзина #{basket_id} заполнена")
    else:
        log(f"   активная корзина #{basket_id} уже с товарами")


def check():
    log("Состояние тестовых данных на стейдже:")
    for cfg in (GARWIN, BUYER2, EMPLOYEE):
        row = user_row(cfg["email"])
        login_ok = bool(ensure_password_login(cfg["email"], cfg["env"])) if row else False
        log(f"  {cfg['email']}: {'есть' if row else 'НЕТ'}"
            + (f", user {row[0]}, account {row[1]}, {row[2]}, саморег={row[4]}, вход по паролю из .env: {login_ok}" if row else ""))
    acc = sql_one(f"select id from accounts where name = {q(BUYER2['account'])} and deleted_at is null")
    seller = sql_one(f"select id from accounts where name = {q(SELLER_NAME)} and is_seller and deleted_at is null")
    if acc and seller:
        c = sql_one(f"select id from contracts where buyer_id = {acc[0]} and seller_id = {seller[0]} and deleted_at is null")
        o = sql_one(f"select count(*) from requests where account_id = {acc[0]} and status not in ('cancelled', 'delivered') and deleted_at is null")
        log(f"  договор «Покупатель 2» с тестовым продавцом: {c[0] if c else 'НЕТ'}; открытых заказов: {o[0] if o else 0}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="только показать, что есть")
    args = ap.parse_args()
    if "stage" not in BASE:
        sys.exit("Скрипт только для стейджа")
    mailpit("/api/v1/messages?limit=1")  # туннель к Mailpit поднят?
    if args.check:
        return check()
    seller = sql_one(f"select id from accounts where name = {q(SELLER_NAME)} and is_seller and deleted_at is null")
    if not seller:
        sys.exit(f"На стейдже нет продавца «{SELLER_NAME}» — сначала восстановите базовые тестовые учётки")
    seller_id = int(seller[0])

    ensure_self_registered(GARWIN)
    admin = ensure_self_registered(BUYER2)
    account_id = ensure_regular(BUYER2["account"])
    wait_contract(account_id, seller_id)
    uid, main_sub, legal_id, addr_id = ensure_buyer2_data(admin, account_id, seller_id)
    ensure_employee(admin, account_id, main_sub)
    ensure_order_and_basket(admin, uid, account_id, seller_id, main_sub, legal_id, addr_id)
    log("\nГотово.")
    check()


if __name__ == "__main__":
    main()
