"""ИС «Фитнес-клуб: учёт абонементов, расписания и дополнительных услуг».

Курсовая работа по дисциплине «Системы управления базами данных».

Запуск:      python3 fitness_club.py
Нужна только библиотека PyQt5:  pip install PyQt5
Сервер базы данных не нужен: используется встроенная в Python СУБД SQLite.
При первом запуске рядом с программой создаётся файл fitness.db
с таблицами и тестовыми данными. Чтобы начать заново — удалите этот файл.

Учётные записи: admin / Admin2026, manager1 / Manager2026, trainer1 / Trainer2026
"""

import csv
import datetime
import decimal
import hashlib
import html
import json
import os
import random
import re
import secrets
import sqlite3
import sys

from PyQt5.QtCore import QDate, QSettings, Qt
from PyQt5.QtGui import QColor, QPageLayout, QPalette, QTextDocument
from PyQt5.QtPrintSupport import QPrinter
from PyQt5.QtWidgets import (
    QAbstractItemView, QAction, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QStackedWidget, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)



# База данных SQLite: схема, бизнес-логика и все запросы приложения. 


class DbError(Exception):
    """Ошибка работы с базой данных с текстом, пригодным для показа пользователю."""



# Строка результата: доступ по индексу и по имени столбца, метод get()


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Row(list):
    def __init__(self, names, values):
        conv = []
        for n, v in zip(names, values):
            if isinstance(v, str) and _DATE_RE.match(v):
                v = datetime.date.fromisoformat(v)
            elif n.startswith("is_") and isinstance(v, int):
                v = bool(v)
            conv.append(v)
        super().__init__(conv)
        self._idx = {n: i for i, n in enumerate(names)}

    def __getitem__(self, key):
        if isinstance(key, str):
            key = self._idx[key]
        return super().__getitem__(key)

    def get(self, key, default=None):
        return self[key] if key in self._idx else default

    def keys(self):
        return list(self._idx)


def _row_factory(cursor, values):
    return Row([d[0] for d in cursor.description], values)


sqlite3.register_adapter(datetime.date, lambda d: d.isoformat())

UNIQUE_MESSAGES = {
    "employees.login": "Сотрудник с таким логином уже существует",
    "clients.phone": "Клиент с таким телефоном уже зарегистрирован",
    "memberships.number": "Абонемент с таким номером уже существует",
    "membership_types.name": "Тип абонемента с таким названием уже существует",
    "activity_types.name": "Направление с таким названием уже существует",
    "halls.name": "Зал с таким названием уже существует",
    "services.name": "Услуга с таким наименованием уже существует",
    "bookings.schedule_id": "Клиент уже записан на это занятие",
}
CHECK_MESSAGES = {
    "chk_phone": "Телефон должен содержать 11 цифр, например +7 (912) 345-67-89",
    "chk_gender": "Пол указывается буквой М или Ж",
    "chk_time": "Время начала указывается в формате ЧЧ:ММ с 07:00 до 22:00",
    "chk_duration": "Длительность занятия — от 30 до 180 минут",
    "chk_dates": "Дата окончания не может быть раньше даты начала",
    "chk_visits": "Количество посещений не может быть отрицательным",
    "chk_positive": "Значение должно быть больше нуля",
    "chk_login": "Логин: от 3 символов, латинские строчные буквы, цифры, «_» и «.»",
    "chk_method": "Неизвестный способ оплаты",
    "chk_pay_target": "Оплата относится либо к абонементу, либо к продаже услуги",
    "chk_status": "Недопустимое значение статуса",
}


def _error_text(exc):
    text = str(exc)
    if "UNIQUE constraint failed" in text:
        for key, msg in UNIQUE_MESSAGES.items():
            if key in text:
                return msg
        return "Такая запись уже существует"
    if "CHECK constraint failed" in text:
        for key, msg in CHECK_MESSAGES.items():
            if key in text:
                return msg
        return "Значение не удовлетворяет ограничениям: " + text.split(":")[-1].strip()
    if "FOREIGN KEY constraint failed" in text:
        return "Запись используется в других данных и не может быть удалена"
    if "NOT NULL constraint failed" in text:
        return "Не заполнено обязательное поле: " + text.split(":")[-1].strip()
    return text


class Database:
    """Соединение с файлом базы данных SQLite."""

    def __init__(self, path):
        new = not os.path.exists(path)
        try:
            self.conn = sqlite3.connect(path)
        except sqlite3.Error as exc:
            raise DbError("Не удалось открыть базу данных:\n" + str(exc))
        self.conn.row_factory = _row_factory
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.create_function("lower_ru", 1, lambda s: s.lower() if isinstance(s, str) else s)
        self.user = "system"
        self.created = False
        if new or not self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'employees'").fetchone():
            self.conn.executescript(SCHEMA)
            fill_test_data(self)
            self.created = True

    def close(self):
        self.conn.close()

    def _run(self, sql, params, fetch):
        try:
            with self.conn:
                cur = self.conn.execute(sql, params or ())
                if fetch == "all":
                    return cur.fetchall()
                if fetch == "one":
                    return cur.fetchone()
                if fetch == "value":
                    row = cur.fetchone()
                    return row[0] if row else None
                return cur.rowcount
        except sqlite3.Error as exc:
            raise DbError(_error_text(exc))

    def query(self, sql, params=None):
        return self._run(sql, params, "all")

    def query_one(self, sql, params=None):
        return self._run(sql, params, "one")

    def value(self, sql, params=None):
        return self._run(sql, params, "value")

    def execute(self, sql, params=None):
        return self._run(sql, params, None)

    def transaction(self, func, *args):
        """Выполняет func(cursor, *args) в одной транзакции: всё или ничего."""
        try:
            with self.conn:
                return func(self.conn.cursor(), *args)
        except sqlite3.Error as exc:
            raise DbError(_error_text(exc))




# Схема базы данных


# Время ЧЧ:ММ в минутах от начала суток (используется в триггерах расписания)
_M = "(CAST(substr({0}, 1, 2) AS INTEGER) * 60 + CAST(substr({0}, 4, 2) AS INTEGER))"


def _busy_trigger(name, event, column, message, exclude_self):
    return """
CREATE TRIGGER {name} BEFORE {event} ON schedule
WHEN EXISTS (SELECT 1 FROM schedule s
              WHERE s.{col} = NEW.{col} AND s.class_date = NEW.class_date
                AND s.status <> 'Отменено' AND NEW.status <> 'Отменено' {excl}
                AND {s_start} < {n_start} + NEW.duration_min
                AND {n_start} < {s_start} + s.duration_min)
BEGIN SELECT RAISE(ABORT, '{msg}'); END;
""".format(name=name, event=event, col=column, msg=message,
           excl="AND s.id <> NEW.id" if exclude_self else "",
           s_start=_M.format("s.start_time"), n_start=_M.format("NEW.start_time"))


SCHEMA = """
CREATE TABLE roles (
    id    INTEGER PRIMARY KEY,
    code  TEXT NOT NULL UNIQUE CHECK (code IN ('admin', 'manager', 'trainer')),
    name  TEXT NOT NULL UNIQUE
);
CREATE TABLE activity_types (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    intensity   TEXT NOT NULL DEFAULT 'Средняя'
                CHECK (intensity IN ('Низкая', 'Средняя', 'Высокая')),
    description TEXT,
    is_active   INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE halls (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    capacity  INTEGER NOT NULL CONSTRAINT chk_positive CHECK (capacity > 0),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE membership_types (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    duration_days INTEGER NOT NULL CONSTRAINT chk_positive CHECK (duration_days > 0),
    visits_limit  INTEGER CONSTRAINT chk_positive CHECK (visits_limit IS NULL OR visits_limit > 0),
    price         REAL NOT NULL CONSTRAINT chk_positive CHECK (price > 0),
    freeze_days   INTEGER NOT NULL DEFAULT 0 CHECK (freeze_days >= 0),
    is_active     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE services (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    unit      TEXT NOT NULL DEFAULT 'шт',
    price     REAL NOT NULL CONSTRAINT chk_positive CHECK (price > 0),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE employees (
    id              INTEGER PRIMARY KEY,
    full_name       TEXT NOT NULL CHECK (trim(full_name) <> ''),
    position        TEXT NOT NULL,
    phone           TEXT,
    role_id         INTEGER NOT NULL REFERENCES roles(id),
    login           TEXT NOT NULL UNIQUE CONSTRAINT chk_login CHECK (length(login) >= 3),
    password_hash   TEXT NOT NULL,
    salt            TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    is_blocked      INTEGER NOT NULL DEFAULT 0,
    is_active       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE clients (
    id         INTEGER PRIMARY KEY,
    full_name  TEXT NOT NULL CHECK (trim(full_name) <> ''),
    phone      TEXT NOT NULL UNIQUE CONSTRAINT chk_phone
               CHECK (phone GLOB '+7 ([0-9][0-9][0-9]) [0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    email      TEXT,
    birth_date TEXT,
    gender     TEXT CONSTRAINT chk_gender CHECK (gender IS NULL OR gender IN ('М', 'Ж')),
    is_active  INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (date('now', 'localtime'))
);
CREATE TABLE memberships (
    id          INTEGER PRIMARY KEY,
    number      TEXT NOT NULL UNIQUE,
    client_id   INTEGER NOT NULL REFERENCES clients(id),
    type_id     INTEGER NOT NULL REFERENCES membership_types(id),
    sale_date   TEXT NOT NULL,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL,
    visits_left INTEGER CONSTRAINT chk_visits CHECK (visits_left IS NULL OR visits_left >= 0),
    price       REAL NOT NULL CONSTRAINT chk_positive CHECK (price > 0),
    freeze_used INTEGER NOT NULL DEFAULT 0 CHECK (freeze_used >= 0),
    freeze_from TEXT,
    freeze_to   TEXT,
    status      TEXT NOT NULL DEFAULT 'Активен'
                CONSTRAINT chk_status CHECK (status IN ('Активен', 'Аннулирован')),
    sold_by     INTEGER NOT NULL REFERENCES employees(id),
    CONSTRAINT chk_dates CHECK (end_date >= start_date)
);
CREATE TABLE schedule (
    id           INTEGER PRIMARY KEY,
    activity_id  INTEGER NOT NULL REFERENCES activity_types(id),
    trainer_id   INTEGER NOT NULL REFERENCES employees(id),
    hall_id      INTEGER NOT NULL REFERENCES halls(id),
    class_date   TEXT NOT NULL,
    start_time   TEXT NOT NULL CONSTRAINT chk_time
                 CHECK (start_time GLOB '[0-2][0-9]:[0-5][0-9]'
                        AND start_time BETWEEN '07:00' AND '22:00'),
    duration_min INTEGER NOT NULL CONSTRAINT chk_duration CHECK (duration_min BETWEEN 30 AND 180),
    max_places   INTEGER NOT NULL CONSTRAINT chk_positive CHECK (max_places > 0),
    status       TEXT NOT NULL DEFAULT 'Запланировано'
                 CONSTRAINT chk_status CHECK (status IN ('Запланировано', 'Проведено', 'Отменено'))
);
CREATE TABLE bookings (
    id            INTEGER PRIMARY KEY,
    schedule_id   INTEGER NOT NULL REFERENCES schedule(id),
    client_id     INTEGER NOT NULL REFERENCES clients(id),
    membership_id INTEGER NOT NULL REFERENCES memberships(id),
    status        TEXT NOT NULL DEFAULT 'Записан'
                  CONSTRAINT chk_status CHECK (status IN ('Записан', 'Посетил', 'Не пришёл', 'Отменена')),
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (schedule_id, client_id)
);
CREATE TABLE service_sales (
    id          INTEGER PRIMARY KEY,
    client_id   INTEGER NOT NULL REFERENCES clients(id),
    service_id  INTEGER NOT NULL REFERENCES services(id),
    quantity    INTEGER NOT NULL CONSTRAINT chk_positive CHECK (quantity > 0),
    price       REAL NOT NULL CONSTRAINT chk_positive CHECK (price > 0),
    sale_date   TEXT NOT NULL,
    employee_id INTEGER NOT NULL REFERENCES employees(id)
);
CREATE TABLE payments (
    id            INTEGER PRIMARY KEY,
    client_id     INTEGER NOT NULL REFERENCES clients(id),
    membership_id INTEGER REFERENCES memberships(id),
    sale_id       INTEGER REFERENCES service_sales(id),
    amount        REAL NOT NULL CONSTRAINT chk_positive CHECK (amount > 0),
    method        TEXT NOT NULL CONSTRAINT chk_method
                  CHECK (method IN ('Наличные', 'Банковская карта', 'Безналичный расчёт')),
    pay_date      TEXT NOT NULL,
    employee_id   INTEGER NOT NULL REFERENCES employees(id),
    CONSTRAINT chk_pay_target CHECK ((membership_id IS NULL) <> (sale_id IS NULL))
);
CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    table_name TEXT NOT NULL,
    operation  TEXT NOT NULL,
    record_id  TEXT,
    old_data   TEXT,
    new_data   TEXT,
    changed_by TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Запись на занятие: наличие мест и открытая запись
CREATE TRIGGER trg_bookings_places BEFORE INSERT ON bookings
WHEN (SELECT count(*) FROM bookings WHERE schedule_id = NEW.schedule_id
       AND status <> 'Отменена') >= (SELECT max_places FROM schedule WHERE id = NEW.schedule_id)
BEGIN SELECT RAISE(ABORT, 'Свободных мест на занятии нет'); END;

CREATE TRIGGER trg_bookings_places_upd BEFORE UPDATE OF status ON bookings
WHEN OLD.status = 'Отменена' AND NEW.status = 'Записан'
 AND (SELECT count(*) FROM bookings WHERE schedule_id = NEW.schedule_id
       AND status <> 'Отменена') >= (SELECT max_places FROM schedule WHERE id = NEW.schedule_id)
BEGIN SELECT RAISE(ABORT, 'Свободных мест на занятии нет'); END;

CREATE TRIGGER trg_bookings_closed BEFORE INSERT ON bookings
WHEN (SELECT status FROM schedule WHERE id = NEW.schedule_id) <> 'Запланировано'
BEGIN SELECT RAISE(ABORT, 'Запись на это занятие закрыта'); END;

-- Посещение списывает занятие с абонемента, отмена отметки — возвращает
CREATE TRIGGER trg_bookings_visit AFTER UPDATE OF status ON bookings
WHEN NEW.status = 'Посетил' AND OLD.status <> 'Посетил'
BEGIN
    UPDATE memberships SET visits_left = visits_left - 1
     WHERE id = NEW.membership_id AND visits_left IS NOT NULL;
END;

CREATE TRIGGER trg_bookings_visit_undo AFTER UPDATE OF status ON bookings
WHEN OLD.status = 'Посетил' AND NEW.status <> 'Посетил'
BEGIN
    UPDATE memberships SET visits_left = visits_left + 1
     WHERE id = NEW.membership_id AND visits_left IS NOT NULL;
END;

-- Расписание: зал и тренер не могут быть заняты двумя занятиями одновременно
""" + _busy_trigger("trg_schedule_hall_ins", "INSERT", "hall_id",
                    "Зал занят в это время другим занятием", False) \
    + _busy_trigger("trg_schedule_hall_upd", "UPDATE", "hall_id",
                    "Зал занят в это время другим занятием", True) \
    + _busy_trigger("trg_schedule_trainer_ins", "INSERT", "trainer_id",
                    "Тренер в это время ведёт другое занятие", False) \
    + _busy_trigger("trg_schedule_trainer_upd", "UPDATE", "trainer_id",
                    "Тренер в это время ведёт другое занятие", True) + """
-- Абонементы не удаляются, а аннулируются
CREATE TRIGGER trg_memberships_no_delete BEFORE DELETE ON memberships
BEGIN SELECT RAISE(ABORT, 'Абонементы не удаляются — используйте аннулирование'); END;

-- Проведённые оплаты нельзя исправлять или удалять
CREATE TRIGGER trg_payments_no_update BEFORE UPDATE ON payments
BEGIN SELECT RAISE(ABORT, 'Изменение оплат запрещено'); END;
CREATE TRIGGER trg_payments_no_delete BEFORE DELETE ON payments
BEGIN SELECT RAISE(ABORT, 'Удаление оплат запрещено'); END;

-- Журнал аудита защищён от изменения и удаления
CREATE TRIGGER trg_audit_readonly_upd BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'Записи журнала аудита не могут изменяться'); END;
CREATE TRIGGER trg_audit_readonly_del BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'Записи журнала аудита не могут удаляться'); END;

CREATE INDEX idx_schedule_date ON schedule(class_date);
CREATE INDEX idx_bookings_schedule ON bookings(schedule_id);
CREATE INDEX idx_bookings_client ON bookings(client_id);
CREATE INDEX idx_memberships_client ON memberships(client_id);
CREATE INDEX idx_payments_membership ON payments(membership_id);
"""

PAY_METHODS = ["Наличные", "Банковская карта", "Безналичный расчёт"]
INTENSITY = ["Низкая", "Средняя", "Высокая"]



# Вспомогательные функции


def _hash(password, salt):
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def _check_password(password):
    if len(password) < 8 or not re.search(r"\d", password) or not re.search(r"[^\W\d_]", password):
        raise DbError("Пароль должен содержать не менее 8 символов, буквы и цифры")


def _audit(cur, user, table, op, record_id, old=None, new=None):
    def dump(d):
        if d is None:
            return None
        d = {k: (v.isoformat() if isinstance(v, datetime.date) else v)
             for k, v in dict(d).items() if k not in ("password_hash", "salt")}
        return json.dumps(d, ensure_ascii=False)
    cur.execute("INSERT INTO audit_log (table_name, operation, record_id, old_data, new_data, "
                "changed_by) VALUES (?, ?, ?, ?, ?, ?)",
                (table, op, str(record_id), dump(old), dump(new), user))


def _row_dict(cur, table, rid):
    r = cur.execute("SELECT * FROM {} WHERE id = ?".format(table), (rid,)).fetchone()
    return {k: r[k] for k in r.keys()} if r else None


def _save(db, table, rid, fields):
    """Универсальное добавление / изменение записи с записью в журнал аудита."""
    def work(cur):
        cols = list(fields)
        if rid is None:
            cur.execute("INSERT INTO {} ({}) VALUES ({})".format(
                table, ", ".join(cols), ", ".join("?" * len(cols))), [fields[c] for c in cols])
            new_id = cur.lastrowid
            _audit(cur, db.user, table, "INSERT", new_id, None, _row_dict(cur, table, new_id))
            return new_id
        old = _row_dict(cur, table, rid)
        cur.execute("UPDATE {} SET {} WHERE id = ?".format(
            table, ", ".join(c + " = ?" for c in cols)), [fields[c] for c in cols] + [rid])
        _audit(cur, db.user, table, "UPDATE", rid, old, _row_dict(cur, table, rid))
        return rid
    return db.transaction(work)


def _nz(s):
    s = (s or "").strip()
    return s or None



# Авторизация и пользователи


def authenticate(db, login, password):
    """Проверка пароля; после 5 неудачных попыток учётная запись блокируется."""
    def work(cur):
        e = cur.execute("SELECT e.*, r.code AS role_code FROM employees e "
                        "JOIN roles r ON r.id = e.role_id WHERE e.login = ?",
                        (login.strip().lower(),)).fetchone()
        if e is None or not e["is_active"]:
            return (False, None, None, None, "Неверный логин или пароль")
        if e["is_blocked"]:
            return (False, None, None, None,
                    "Учётная запись заблокирована. Обратитесь к администратору")
        if _hash(password, e["salt"]) != e["password_hash"]:
            attempts = e["failed_attempts"] + 1
            cur.execute("UPDATE employees SET failed_attempts = ?, is_blocked = ? WHERE id = ?",
                        (attempts, int(attempts >= 5), e["id"]))
            if attempts >= 5:
                return (False, None, None, None,
                        "Превышено число попыток входа. Учётная запись заблокирована")
            return (False, None, None, None, "Неверный логин или пароль")
        cur.execute("UPDATE employees SET failed_attempts = 0 WHERE id = ?", (e["id"],))
        db.user = e["login"]
        return (True, e["id"], e["full_name"], e["role_code"], "Добро пожаловать")
    return db.transaction(work)


def get_employees(db):
    return db.query(
        "SELECT e.id, e.full_name, e.position, r.name AS role, e.login, e.phone, "
        "       CASE WHEN NOT e.is_active THEN 'Уволен' "
        "            WHEN e.is_blocked THEN 'Заблокирован' ELSE 'Активен' END AS state, "
        "       e.failed_attempts, r.code AS role_code, e.is_active, e.is_blocked "
        "FROM employees e JOIN roles r ON r.id = e.role_id "
        "ORDER BY e.is_active DESC, r.id, e.full_name")


def get_trainers(db):
    return db.query("SELECT e.id, e.full_name FROM employees e JOIN roles r ON r.id = e.role_id "
                    "WHERE r.code = 'trainer' AND e.is_active ORDER BY e.full_name")


def get_roles(db):
    return db.query("SELECT code, name FROM roles ORDER BY id")


def add_employee(db, full_name, position, phone, role_code, login, password):
    _check_password(password)
    salt = secrets.token_hex(16)
    role = db.value("SELECT id FROM roles WHERE code = ?", (role_code,))
    login = login.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.]{3,50}", login):
        raise DbError(CHECK_MESSAGES["chk_login"])
    _save(db, "employees", None, {
        "full_name": full_name.strip(), "position": position.strip(), "phone": _nz(phone),
        "role_id": role, "login": login, "password_hash": _hash(password, salt), "salt": salt})


def _check_last_admin(db, emp_id, disabling):
    if not disabling:
        return
    is_admin = db.value("SELECT count(*) FROM employees e JOIN roles r ON r.id = e.role_id "
                        "WHERE e.id = ? AND r.code = 'admin'", (emp_id,))
    others = db.value("SELECT count(*) FROM employees e JOIN roles r ON r.id = e.role_id "
                      "WHERE r.code = 'admin' AND e.is_active AND NOT e.is_blocked AND e.id <> ?",
                      (emp_id,))
    if is_admin and not others:
        raise DbError("Нельзя отключить последнего активного администратора")


def update_employee(db, emp_id, full_name, position, phone, role_code):
    role = db.value("SELECT id FROM roles WHERE code = ?", (role_code,))
    _check_last_admin(db, emp_id, role_code != "admin")
    _save(db, "employees", emp_id, {"full_name": full_name, "position": position,
                                    "phone": _nz(phone), "role_id": role})


def set_password(db, emp_id, password):
    _check_password(password)
    salt = secrets.token_hex(16)
    _save(db, "employees", emp_id, {"salt": salt, "password_hash": _hash(password, salt),
                                    "failed_attempts": 0, "is_blocked": 0})


def set_employee_blocked(db, emp_id, blocked):
    _check_last_admin(db, emp_id, blocked)
    _save(db, "employees", emp_id, {"is_blocked": int(blocked), "failed_attempts": 0})


def set_employee_active(db, emp_id, active):
    _check_last_admin(db, emp_id, not active)
    if not active and db.value(
            "SELECT count(*) FROM schedule WHERE trainer_id = ? AND status = 'Запланировано' "
            "AND class_date >= date('now', 'localtime')", (emp_id,)):
        raise DbError("У тренера есть запланированные занятия — сначала назначьте "
                      "на них другого тренера")
    _save(db, "employees", emp_id, {"is_active": int(active)})





# Справочники: направления, залы, типы абонементов, дополнительные услуги


def get_activities(db, only_active=False):
    return db.query("SELECT id, name, intensity, description, is_active FROM activity_types "
                    "WHERE is_active OR NOT ? ORDER BY name", (only_active,))


def save_activity(db, act_id, name, intensity, description, is_active=True):
    _save(db, "activity_types", act_id, {"name": name.strip(), "intensity": intensity,
                                         "description": _nz(description),
                                         "is_active": int(is_active)})


def get_halls(db, only_active=False):
    return db.query("SELECT id, name, capacity, is_active FROM halls "
                    "WHERE is_active OR NOT ? ORDER BY name", (only_active,))


def save_hall(db, hall_id, name, capacity, is_active=True):
    if hall_id is not None:
        over = db.value("SELECT max(max_places) FROM schedule WHERE hall_id = ? "
                        "AND status = 'Запланировано'", (hall_id,))
        if over and capacity < over:
            raise DbError("В зале запланированы занятия на {} мест — вместимость не может "
                          "быть меньше".format(over))
    _save(db, "halls", hall_id, {"name": name.strip(), "capacity": capacity,
                                 "is_active": int(is_active)})


def get_membership_types(db, only_active=False):
    return db.query(
        "SELECT id, name, duration_days, "
        "       CASE WHEN visits_limit IS NULL THEN 'Безлимит' ELSE visits_limit END AS visits, "
        "       price, freeze_days, is_active, visits_limit "
        "FROM membership_types WHERE is_active OR NOT ? ORDER BY price", (only_active,))


def save_membership_type(db, type_id, name, duration_days, visits_limit, price, freeze_days,
                         is_active=True):
    _save(db, "membership_types", type_id, {
        "name": name.strip(), "duration_days": duration_days,
        "visits_limit": visits_limit or None, "price": price, "freeze_days": freeze_days,
        "is_active": int(is_active)})


def get_services(db, only_active=False):
    return db.query("SELECT id, name, unit, price, is_active FROM services "
                    "WHERE is_active OR NOT ? ORDER BY name", (only_active,))


def save_service(db, srv_id, name, unit, price, is_active=True):
    _save(db, "services", srv_id, {"name": name.strip(), "unit": unit.strip() or "шт",
                                   "price": price, "is_active": int(is_active)})



# Клиенты


def normalize_phone(phone):
    """Приводит телефон к виду +7 (912) 345-67-89; некорректный оставляет как есть."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits[0] in "78":
        return "+7 ({}) {}-{}-{}".format(digits[1:4], digits[4:7], digits[7:9], digits[9:11])
    return (phone or "").strip()


# Состояние абонемента на текущую дату
MEMBERSHIP_STATE = """
    CASE WHEN m.status = 'Аннулирован' THEN 'Аннулирован'
         WHEN m.end_date < date('now', 'localtime') THEN 'Истёк'
         WHEN m.visits_left = 0 THEN 'Использован'
         WHEN date('now', 'localtime') BETWEEN m.freeze_from AND m.freeze_to THEN 'Заморожен'
         WHEN m.start_date > date('now', 'localtime') THEN 'Не начат'
         ELSE 'Действует' END
"""
M_PAID = "(SELECT coalesce(sum(p.amount), 0) FROM payments p WHERE p.membership_id = m.id)"


def get_clients(db, search="", only_active=False):
    s = "%" + search.lower() + "%"
    return db.query(
        "SELECT c.id, c.full_name, c.phone, c.email, c.birth_date, c.gender, "
        "       (SELECT t.name || ' до ' || strftime('%d.%m.%Y', m.end_date) "
        "          FROM memberships m JOIN membership_types t ON t.id = m.type_id "
        "         WHERE m.client_id = c.id AND m.status = 'Активен' "
        "           AND m.end_date >= date('now', 'localtime') "
        "           AND coalesce(m.visits_left, 1) > 0 "
        "         ORDER BY m.end_date DESC LIMIT 1) AS membership, "
        "       (SELECT count(*) FROM bookings b WHERE b.client_id = c.id "
        "           AND b.status = 'Посетил') AS visits, "
        "       c.created_at, c.is_active "
        "FROM clients c "
        "WHERE (c.is_active OR NOT ?) "
        "  AND (lower_ru(c.full_name) LIKE ? OR c.phone LIKE ?) "
        "ORDER BY c.full_name", (only_active, s, s))


def save_client(db, client_id, full_name, phone, email, birth_date, gender, is_active=True):
    if not (full_name or "").strip():
        raise DbError("Укажите ФИО клиента")
    if birth_date is not None:
        today = datetime.date.today()
        age = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month,
                                                                         birth_date.day))
        if age < 14:
            raise DbError("Клиенту должно быть не меньше 14 лет")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
        raise DbError("Некорректный адрес электронной почты")
    return _save(db, "clients", client_id, {
        "full_name": full_name.strip(), "phone": normalize_phone(phone), "email": _nz(email),
        "birth_date": birth_date, "gender": gender or None, "is_active": int(is_active)})


# Абонементы и оплаты

MEMBERSHIPS_SQL = """
SELECT m.id, m.number, c.full_name AS client, t.name AS type, m.sale_date, m.start_date,
       m.end_date, CASE WHEN m.visits_left IS NULL THEN 'Безлимит' ELSE m.visits_left END
       AS visits, {state} AS state, m.price, {paid} AS paid,
       round(m.price - {paid}, 2) AS debt, m.freeze_used, t.freeze_days,
       m.freeze_from, m.freeze_to, e.full_name AS seller, m.client_id, m.type_id,
       m.visits_left, m.status, c.phone
  FROM memberships m
  JOIN clients c          ON c.id = m.client_id
  JOIN membership_types t ON t.id = m.type_id
  JOIN employees e        ON e.id = m.sold_by
""".format(state=MEMBERSHIP_STATE, paid=M_PAID)


def get_memberships(db, client_id=None):
    return db.query(MEMBERSHIPS_SQL + " WHERE (? IS NULL OR m.client_id = ?) "
                    "ORDER BY m.start_date DESC, m.id DESC", (client_id, client_id))


def get_membership(db, mid):
    return db.query_one(MEMBERSHIPS_SQL + " WHERE m.id = ?", (mid,))


def sell_membership(db, client_id, type_id, start_date, employee_id, sale_date=None):
    """Продажа абонемента: номер АБ-ГГГГ-NNNNN, срок и посещения по типу."""
    sale_date = sale_date or datetime.date.today()
    if start_date < sale_date:
        raise DbError("Дата начала абонемента не может быть раньше даты продажи")
    if start_date > sale_date + datetime.timedelta(days=60):
        raise DbError("Абонемент можно продать с началом не позднее чем через 60 дней")

    def work(cur):
        c = cur.execute("SELECT is_active FROM clients WHERE id = ?", (client_id,)).fetchone()
        if c is None or not c["is_active"]:
            raise DbError("Клиент не найден или неактивен")
        t = cur.execute("SELECT * FROM membership_types WHERE id = ?", (type_id,)).fetchone()
        if t is None or not t["is_active"]:
            raise DbError("Тип абонемента не продаётся")
        end = start_date + datetime.timedelta(days=t["duration_days"] - 1)
        busy = cur.execute(
            "SELECT number FROM memberships WHERE client_id = ? AND status = 'Активен' "
            "AND start_date <= ? AND end_date >= ? AND coalesce(visits_left, 1) > 0",
            (client_id, end, start_date)).fetchone()
        if busy:
            raise DbError("У клиента уже есть абонемент {} на этот период".format(busy[0]))
        n = cur.execute("SELECT count(*) FROM memberships WHERE number LIKE ?",
                        ("АБ-{}-%".format(sale_date.year),)).fetchone()[0] + 1
        number = "АБ-{}-{:05d}".format(sale_date.year, n)
        cur.execute("INSERT INTO memberships (number, client_id, type_id, sale_date, start_date, "
                    "end_date, visits_left, price, sold_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (number, client_id, type_id, sale_date, start_date, end,
                     t["visits_limit"], t["price"], employee_id))
        mid = cur.lastrowid
        _audit(cur, db.user, "memberships", "INSERT", mid, None,
               _row_dict(cur, "memberships", mid))
        return mid
    return db.transaction(work)


def _m_paid(cur, mid):
    m = cur.execute("SELECT price, status FROM memberships WHERE id = ?", (mid,)).fetchone()
    paid = cur.execute("SELECT coalesce(sum(amount), 0) FROM payments WHERE membership_id = ?",
                       (mid,)).fetchone()[0]
    return m, round(paid, 2)


def add_payment(db, membership_id, amount, method, employee_id, day=None):
    day = day or datetime.date.today()

    def work(cur):
        m, paid = _m_paid(cur, membership_id)
        if m is None:
            raise DbError("Абонемент не найден")
        if m["status"] == "Аннулирован":
            raise DbError("Абонемент аннулирован")
        debt = round(m["price"] - paid, 2)
        if amount > debt + 0.005:
            raise DbError("Сумма оплаты превышает долг по абонементу ({:,.2f} руб.)".format(
                debt).replace(",", " "))
        client = cur.execute("SELECT client_id FROM memberships WHERE id = ?",
                             (membership_id,)).fetchone()[0]
        cur.execute("INSERT INTO payments (client_id, membership_id, amount, method, pay_date, "
                    "employee_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (client, membership_id, round(amount, 2), method, day, employee_id))
        _audit(cur, db.user, "payments", "INSERT", cur.lastrowid, None,
               _row_dict(cur, "payments", cur.lastrowid))
    db.transaction(work)


def freeze_membership(db, mid, date_from, days, day=None):
    """Заморозка: срок продлевается на число дней заморозки в пределах лимита типа."""
    day = day or datetime.date.today()
    if days <= 0:
        raise DbError("Укажите число дней заморозки")
    if date_from < day:
        raise DbError("Заморозка не может начинаться в прошлом")

    def work(cur):
        m = cur.execute("SELECT m.*, t.freeze_days FROM memberships m JOIN membership_types t "
                        "ON t.id = m.type_id WHERE m.id = ?", (mid,)).fetchone()
        if m["status"] == "Аннулирован" or m["end_date"] < day:
            raise DbError("Заморозить можно только действующий абонемент")
        if m["freeze_to"] is not None and m["freeze_to"] >= day:
            raise DbError("Абонемент уже заморожен до {}".format(
                m["freeze_to"].strftime("%d.%m.%Y")))
        rest = m["freeze_days"] - m["freeze_used"]
        if days > rest:
            raise DbError("Превышен допустимый срок заморозки: доступно {} дн.".format(rest))
        if not (m["start_date"] <= date_from <= m["end_date"]):
            raise DbError("Дата начала заморозки должна входить в срок действия абонемента")
        date_to = date_from + datetime.timedelta(days=days - 1)
        if cur.execute("SELECT count(*) FROM bookings b JOIN schedule s ON s.id = b.schedule_id "
                       "WHERE b.membership_id = ? AND b.status = 'Записан' "
                       "AND s.class_date BETWEEN ? AND ?", (mid, date_from, date_to)).fetchone()[0]:
            raise DbError("На период заморозки у клиента есть записи на занятия — "
                          "сначала отмените их")
        old = _row_dict(cur, "memberships", mid)
        cur.execute("UPDATE memberships SET freeze_from = ?, freeze_to = ?, "
                    "freeze_used = freeze_used + ?, end_date = date(end_date, ?) WHERE id = ?",
                    (date_from, date_to, days, "+{} days".format(days), mid))
        _audit(cur, db.user, "memberships", "UPDATE", mid, old, _row_dict(cur, "memberships", mid))
    db.transaction(work)


def annul_membership(db, mid):
    def work(cur):
        m = _row_dict(cur, "memberships", mid)
        if m["status"] == "Аннулирован":
            raise DbError("Абонемент уже аннулирован")
        if cur.execute("SELECT count(*) FROM payments WHERE membership_id = ?",
                       (mid,)).fetchone()[0]:
            raise DbError("По абонементу есть оплаты — аннулирование невозможно")
        if cur.execute("SELECT count(*) FROM bookings WHERE membership_id = ? "
                       "AND status = 'Посетил'", (mid,)).fetchone()[0]:
            raise DbError("По абонементу уже были посещения — аннулирование невозможно")
        for b in cur.execute("SELECT id FROM bookings WHERE membership_id = ? "
                             "AND status = 'Записан'", (mid,)).fetchall():
            _set_booking(cur, db, b["id"], "Отменена")
        cur.execute("UPDATE memberships SET status = 'Аннулирован' WHERE id = ?", (mid,))
        _audit(cur, db.user, "memberships", "UPDATE", mid, m, _row_dict(cur, "memberships", mid))
    db.transaction(work)



# Расписание и запись на занятия


WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

SCHEDULE_SQL = """
SELECT s.id, s.class_date, '' AS weekday, s.start_time, a.name AS activity,
       e.full_name AS trainer, h.name AS hall, s.max_places,
       (SELECT count(*) FROM bookings b WHERE b.schedule_id = s.id
          AND b.status <> 'Отменена') AS booked,
       s.max_places - (SELECT count(*) FROM bookings b WHERE b.schedule_id = s.id
          AND b.status <> 'Отменена') AS free,
       (SELECT count(*) FROM bookings b WHERE b.schedule_id = s.id
          AND b.status = 'Посетил') AS visited,
       s.status, s.duration_min, s.activity_id, s.trainer_id, s.hall_id, a.intensity
  FROM schedule s
  JOIN activity_types a ON a.id = s.activity_id
  JOIN employees e      ON e.id = s.trainer_id
  JOIN halls h          ON h.id = s.hall_id
"""


def _weekday(rows):
    for r in rows:
        r[2] = WEEKDAYS[r[1].weekday()]
    return rows


def get_schedule(db, date_from, date_to, activity_id=None, trainer_id=None, hall_id=None):
    return _weekday(db.query(
        SCHEDULE_SQL + " WHERE s.class_date BETWEEN ? AND ? AND (? IS NULL OR s.activity_id = ?) "
        "AND (? IS NULL OR s.trainer_id = ?) AND (? IS NULL OR s.hall_id = ?) "
        "ORDER BY s.class_date, s.start_time, h.name",
        (date_from, date_to, activity_id, activity_id, trainer_id, trainer_id, hall_id, hall_id)))


def get_class(db, class_id):
    r = db.query_one(SCHEDULE_SQL + " WHERE s.id = ?", (class_id,))
    return _weekday([r])[0] if r else None


def save_class(db, class_id, activity_id, trainer_id, hall_id, class_date, start_time,
               duration_min, max_places, day=None):
    day = day or datetime.date.today()
    start_time = (start_time or "").strip()
    if re.fullmatch(r"\d:\d\d", start_time):
        start_time = "0" + start_time

    def work(cur):
        if class_id is None and class_date < day:
            raise DbError("Нельзя добавить занятие на прошедшую дату")
        cap = cur.execute("SELECT capacity, is_active FROM halls WHERE id = ?",
                          (hall_id,)).fetchone()
        if not cap["is_active"]:
            raise DbError("Зал не используется")
        if max_places > cap["capacity"]:
            raise DbError("Число мест больше вместимости зала ({})".format(cap["capacity"]))
        tr = cur.execute("SELECT r.code, e.is_active FROM employees e JOIN roles r "
                         "ON r.id = e.role_id WHERE e.id = ?", (trainer_id,)).fetchone()
        if tr is None or tr["code"] != "trainer" or not tr["is_active"]:
            raise DbError("Занятие может вести только действующий тренер")
        fields = {"activity_id": activity_id, "trainer_id": trainer_id, "hall_id": hall_id,
                  "class_date": class_date, "start_time": start_time,
                  "duration_min": duration_min, "max_places": max_places}
        if class_id is None:
            cur.execute("INSERT INTO schedule ({}) VALUES ({})".format(
                ", ".join(fields), ", ".join("?" * len(fields))), list(fields.values()))
            new_id = cur.lastrowid
            _audit(cur, db.user, "schedule", "INSERT", new_id, None,
                   _row_dict(cur, "schedule", new_id))
            return new_id
        old = _row_dict(cur, "schedule", class_id)
        if old["status"] != "Запланировано":
            raise DbError("Изменять можно только запланированное занятие")
        booked = cur.execute("SELECT count(*) FROM bookings WHERE schedule_id = ? "
                             "AND status <> 'Отменена'", (class_id,)).fetchone()[0]
        if max_places < booked:
            raise DbError("На занятие уже записано {} чел. — мест не может быть меньше".format(
                booked))
        cur.execute("UPDATE schedule SET {} WHERE id = ?".format(
            ", ".join(k + " = ?" for k in fields)), list(fields.values()) + [class_id])
        _audit(cur, db.user, "schedule", "UPDATE", class_id, old,
               _row_dict(cur, "schedule", class_id))
        return class_id
    return db.transaction(work)


def _set_booking(cur, db, booking_id, status):
    old = _row_dict(cur, "bookings", booking_id)
    cur.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, booking_id))
    _audit(cur, db.user, "bookings", "UPDATE", booking_id, old,
           _row_dict(cur, "bookings", booking_id))


def _set_class_status(cur, db, class_id, status):
    old = _row_dict(cur, "schedule", class_id)
    cur.execute("UPDATE schedule SET status = ? WHERE id = ?", (status, class_id))
    _audit(cur, db.user, "schedule", "UPDATE", class_id, old, _row_dict(cur, "schedule", class_id))


def cancel_class(db, class_id):
    """Отмена занятия: все записи клиентов отменяются."""
    def work(cur):
        s = _row_dict(cur, "schedule", class_id)
        if s["status"] != "Запланировано":
            raise DbError("Отменить можно только запланированное занятие")
        for b in cur.execute("SELECT id FROM bookings WHERE schedule_id = ? "
                             "AND status = 'Записан'", (class_id,)).fetchall():
            _set_booking(cur, db, b["id"], "Отменена")
        _set_class_status(cur, db, class_id, "Отменено")
    db.transaction(work)


def get_bookings(db, class_id):
    return db.query(
        "SELECT b.id, c.full_name AS client, c.phone, m.number, t.name AS type, "
        "       CASE WHEN m.visits_left IS NULL THEN 'Безлимит' ELSE m.visits_left END "
        "       AS visits_left, b.status, b.created_at, b.client_id "
        "FROM bookings b JOIN clients c ON c.id = b.client_id "
        "JOIN memberships m ON m.id = b.membership_id "
        "JOIN membership_types t ON t.id = m.type_id "
        "WHERE b.schedule_id = ? ORDER BY b.status = 'Отменена', c.full_name", (class_id,))


def get_client_visits(db, client_id):
    return db.query(
        "SELECT b.id, s.class_date, s.start_time, a.name AS activity, e.full_name AS trainer, "
        "       h.name AS hall, m.number, b.status "
        "FROM bookings b JOIN schedule s ON s.id = b.schedule_id "
        "JOIN activity_types a ON a.id = s.activity_id JOIN employees e ON e.id = s.trainer_id "
        "JOIN halls h ON h.id = s.hall_id JOIN memberships m ON m.id = b.membership_id "
        "WHERE b.client_id = ? ORDER BY s.class_date DESC, s.start_time DESC", (client_id,))


def _usable_membership(cur, client_id, class_date):
    """Оплаченный действующий абонемент клиента на дату занятия с доступными посещениями."""
    return cur.execute(
        "SELECT m.id FROM memberships m WHERE m.client_id = ? AND m.status = 'Активен' "
        "  AND ? BETWEEN m.start_date AND m.end_date "
        "  AND NOT (? BETWEEN coalesce(m.freeze_from, '9') AND coalesce(m.freeze_to, '0')) "
        "  AND " + M_PAID + " >= m.price - 0.005 "
        "  AND (m.visits_left IS NULL OR m.visits_left > (SELECT count(*) FROM bookings x "
        "       WHERE x.membership_id = m.id AND x.status = 'Записан')) "
        "ORDER BY m.visits_left IS NULL, m.end_date LIMIT 1",
        (client_id, class_date, class_date)).fetchone()


def book_client(db, class_id, client_id, day=None):
    """Запись клиента на занятие по подходящему абонементу."""
    day = day or datetime.date.today()

    def work(cur):
        s = _row_dict(cur, "schedule", class_id)
        if s is None:
            raise DbError("Занятие не найдено")
        if datetime.date.fromisoformat(str(s["class_date"])) < day:
            raise DbError("Нельзя записаться на прошедшее занятие")
        c = cur.execute("SELECT is_active FROM clients WHERE id = ?", (client_id,)).fetchone()
        if c is None or not c["is_active"]:
            raise DbError("Клиент не найден или неактивен")
        m = _usable_membership(cur, client_id, s["class_date"])
        if m is None:
            raise DbError("У клиента нет оплаченного действующего абонемента с доступными "
                          "посещениями на дату занятия")
        old = cur.execute("SELECT id, status FROM bookings WHERE schedule_id = ? "
                          "AND client_id = ?", (class_id, client_id)).fetchone()
        if old is not None and old["status"] == "Отменена":
            if s["status"] != "Запланировано":
                raise DbError("Запись на это занятие закрыта")
            o = _row_dict(cur, "bookings", old["id"])
            cur.execute("UPDATE bookings SET status = 'Записан', membership_id = ? WHERE id = ?",
                        (m["id"], old["id"]))
            _audit(cur, db.user, "bookings", "UPDATE", old["id"], o,
                   _row_dict(cur, "bookings", old["id"]))
            return old["id"]
        cur.execute("INSERT INTO bookings (schedule_id, client_id, membership_id) VALUES (?, ?, ?)",
                    (class_id, client_id, m["id"]))
        bid = cur.lastrowid
        _audit(cur, db.user, "bookings", "INSERT", bid, None, _row_dict(cur, "bookings", bid))
        return bid
    return db.transaction(work)


def cancel_booking(db, booking_id, day=None):
    day = day or datetime.date.today()

    def work(cur):
        b = cur.execute("SELECT b.status, s.class_date FROM bookings b JOIN schedule s "
                        "ON s.id = b.schedule_id WHERE b.id = ?", (booking_id,)).fetchone()
        if b["status"] != "Записан":
            raise DbError("Отменить можно только действующую запись")
        if b["class_date"] < day:
            raise DbError("Занятие уже прошло — запись нельзя отменить")
        _set_booking(cur, db, booking_id, "Отменена")
    db.transaction(work)


def mark_attendance(db, booking_id, visited, day=None):
    """Отметка тренера: клиент пришёл / не пришёл."""
    day = day or datetime.date.today()

    def work(cur):
        b = cur.execute("SELECT b.status, s.class_date, s.status AS class_status, s.id AS sid "
                        "FROM bookings b JOIN schedule s ON s.id = b.schedule_id "
                        "WHERE b.id = ?", (booking_id,)).fetchone()
        if b["class_date"] > day:
            raise DbError("Отмечать посещение можно только в день занятия или позже")
        if b["class_status"] == "Отменено":
            raise DbError("Занятие отменено")
        if b["status"] == "Отменена":
            raise DbError("Запись клиента отменена")
        _set_booking(cur, db, booking_id, "Посетил" if visited else "Не пришёл")
        if b["class_status"] == "Запланировано":
            _set_class_status(cur, db, b["sid"], "Проведено")
    db.transaction(work)


def finish_class(db, class_id, day=None):
    """Завершение занятия: неотмеченные записи считаются неявкой."""
    day = day or datetime.date.today()

    def work(cur):
        s = _row_dict(cur, "schedule", class_id)
        if s["status"] == "Отменено":
            raise DbError("Занятие отменено")
        if datetime.date.fromisoformat(str(s["class_date"])) > day:
            raise DbError("Занятие ещё не состоялось")
        for b in cur.execute("SELECT id FROM bookings WHERE schedule_id = ? "
                             "AND status = 'Записан'", (class_id,)).fetchall():
            _set_booking(cur, db, b["id"], "Не пришёл")
        if s["status"] == "Запланировано":
            _set_class_status(cur, db, class_id, "Проведено")
    db.transaction(work)



# Дополнительные услуги


def get_service_sales(db, date_from, date_to, search=""):
    s = "%" + search.lower() + "%"
    return db.query(
        "SELECT ss.id, ss.sale_date, c.full_name AS client, v.name AS service, ss.quantity, "
        "       v.unit, ss.price, round(ss.quantity * ss.price, 2) AS amount, p.method, "
        "       e.full_name AS employee "
        "FROM service_sales ss JOIN clients c ON c.id = ss.client_id "
        "JOIN services v ON v.id = ss.service_id JOIN employees e ON e.id = ss.employee_id "
        "LEFT JOIN payments p ON p.sale_id = ss.id "
        "WHERE ss.sale_date BETWEEN ? AND ? "
        "  AND (lower_ru(c.full_name) LIKE ? OR lower_ru(v.name) LIKE ?) "
        "ORDER BY ss.sale_date DESC, ss.id DESC", (date_from, date_to, s, s))


def sell_service(db, client_id, service_id, quantity, method, employee_id, day=None):
    """Продажа дополнительной услуги с оплатой в одной транзакции."""
    day = day or datetime.date.today()
    if quantity <= 0:
        raise DbError("Количество должно быть больше нуля")

    def work(cur):
        v = cur.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()
        if v is None or not v["is_active"]:
            raise DbError("Услуга не оказывается")
        c = cur.execute("SELECT is_active FROM clients WHERE id = ?", (client_id,)).fetchone()
        if c is None or not c["is_active"]:
            raise DbError("Клиент не найден или неактивен")
        cur.execute("INSERT INTO service_sales (client_id, service_id, quantity, price, sale_date, "
                    "employee_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (client_id, service_id, quantity, v["price"], day, employee_id))
        sid = cur.lastrowid
        _audit(cur, db.user, "service_sales", "INSERT", sid, None,
               _row_dict(cur, "service_sales", sid))
        cur.execute("INSERT INTO payments (client_id, sale_id, amount, method, pay_date, "
                    "employee_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (client_id, sid, round(quantity * v["price"], 2), method, day, employee_id))
        _audit(cur, db.user, "payments", "INSERT", cur.lastrowid, None,
               _row_dict(cur, "payments", cur.lastrowid))
        return sid
    return db.transaction(work)



# Отчёты и аудит


REPORTS = {
    "revenue": (
        "Выручка по абонементам и услугам",
        "SELECT 'Абонемент «' || t.name || '»', count(DISTINCT m.id), round(sum(p.amount), 2) "
        "FROM payments p JOIN memberships m ON m.id = p.membership_id "
        "JOIN membership_types t ON t.id = m.type_id WHERE p.pay_date BETWEEN ? AND ? "
        "GROUP BY t.name "
        "UNION ALL "
        "SELECT 'Услуга «' || v.name || '»', count(DISTINCT ss.id), round(sum(p.amount), 2) "
        "FROM payments p JOIN service_sales ss ON ss.id = p.sale_id "
        "JOIN services v ON v.id = ss.service_id WHERE p.pay_date BETWEEN ? AND ? "
        "GROUP BY v.name ORDER BY 3 DESC",
        ["Источник выручки", "Продаж", "Выручка, руб."], True),
    "attendance": (
        "Посещаемость по направлениям",
        "SELECT a.name, count(DISTINCT s.id), sum(s.max_places), "
        "       (SELECT count(*) FROM bookings b JOIN schedule x ON x.id = b.schedule_id "
        "         WHERE x.activity_id = a.id AND x.status = 'Проведено' "
        "           AND x.class_date BETWEEN ? AND ? AND b.status = 'Посетил'), "
        "       round(100.0 * (SELECT count(*) FROM bookings b JOIN schedule x "
        "         ON x.id = b.schedule_id WHERE x.activity_id = a.id "
        "         AND x.status = 'Проведено' AND x.class_date BETWEEN ? AND ? "
        "         AND b.status = 'Посетил') / sum(s.max_places), 1) "
        "FROM schedule s JOIN activity_types a ON a.id = s.activity_id "
        "WHERE s.status = 'Проведено' AND s.class_date BETWEEN ? AND ? "
        "GROUP BY a.id ORDER BY 5 DESC",
        ["Направление", "Проведено занятий", "Мест", "Посещений", "Заполняемость, %"], True),
    "trainer_load": (
        "Загрузка тренеров",
        "SELECT e.full_name, count(*), round(sum(s.duration_min) / 60.0, 1), "
        "       sum((SELECT count(*) FROM bookings b WHERE b.schedule_id = s.id "
        "            AND b.status = 'Посетил')), "
        "       round(1.0 * sum((SELECT count(*) FROM bookings b WHERE b.schedule_id = s.id "
        "            AND b.status = 'Посетил')) / count(*), 1) "
        "FROM schedule s JOIN employees e ON e.id = s.trainer_id "
        "WHERE s.status = 'Проведено' AND s.class_date BETWEEN ? AND ? "
        "GROUP BY e.id ORDER BY 3 DESC",
        ["Тренер", "Проведено занятий", "Часов", "Посещений", "В среднем на занятии"], True),
    "membership_sales": (
        "Продажи абонементов по типам",
        "SELECT t.name, count(*), round(sum(m.price), 2), "
        "       round(sum(" + M_PAID + "), 2) "
        "FROM memberships m JOIN membership_types t ON t.id = m.type_id "
        "WHERE m.status = 'Активен' AND m.sale_date BETWEEN ? AND ? "
        "GROUP BY t.name ORDER BY 3 DESC",
        ["Тип абонемента", "Продано", "Стоимость, руб.", "Оплачено, руб."], True),
    "debts": (
        "Неоплаченные абонементы (на текущий момент)",
        "SELECT number, client, phone, type, start_date, price, paid, debt FROM (" +
        MEMBERSHIPS_SQL + ") WHERE debt > 0.005 AND status = 'Активен' ORDER BY debt DESC",
        ["№ абонемента", "Клиент", "Телефон", "Тип", "Начало", "Стоимость, руб.",
         "Оплачено, руб.", "Долг, руб."], False),
    "expiring": (
        "Абонементы, заканчивающиеся в ближайшие 14 дней",
        "SELECT number, client, phone, type, end_date, visits FROM (" + MEMBERSHIPS_SQL +
        ") WHERE state = 'Действует' AND end_date <= date('now', 'localtime', '+14 days') "
        "ORDER BY end_date",
        ["№ абонемента", "Клиент", "Телефон", "Тип", "Действует до", "Осталось посещений"],
        False),
}


def run_report(db, key, date_from, date_to):
    title, sql, headers, with_period = REPORTS[key]
    n = sql.count("?")
    params = (date_from, date_to) * (n // 2) if with_period else None
    rows = db.query(sql, params)
    return title, headers, rows


def get_audit(db, date_from, date_to, table_name=None):
    return db.query(
        "SELECT changed_at, changed_by, table_name, operation, record_id, old_data, new_data "
        "FROM audit_log WHERE date(changed_at) BETWEEN ? AND ? "
        "AND (? IS NULL OR table_name = ?) ORDER BY id DESC LIMIT 2000",
        (date_from, date_to, table_name, table_name))



# Тестовые данные: моделирование работы фитнес-клуба за последние ~2,5 месяца


def fill_test_data(db):
    db.user = "system_import"
    db.conn.executemany("INSERT INTO roles (code, name) VALUES (?, ?)", [
        ("admin", "Администратор"), ("manager", "Менеджер"), ("trainer", "Тренер")])
    db.conn.commit()
    for e in [("Воронцова Марина Сергеевна", "Управляющий фитнес-клубом", "+7 (3532) 45-10-01", "admin", "admin", "Admin2026"),
              ("Гусева Анастасия Олеговна", "Менеджер ресепшн", "+7 (912) 845-20-11", "manager", "manager1", "Manager2026"),
              ("Рябов Кирилл Андреевич", "Менеджер ресепшн", "+7 (922) 301-55-47", "manager", "manager2", "Manager2026"),
              ("Белоусова Дарья Игоревна", "Тренер групповых программ", "+7 (903) 610-12-34", "trainer", "trainer1", "Trainer2026"),
              ("Ковалёв Артём Денисович", "Тренер по функциональному тренингу", "+7 (987) 455-77-02", "trainer", "trainer2", "Trainer2026"),
              ("Сафина Алия Рашидовна", "Инструктор по йоге и пилатесу", "+7 (932) 702-18-90", "trainer", "trainer3", "Trainer2026"),
              ("Петренко Максим Олегович", "Тренер сайкл-студии", "+7 (961) 239-40-66", "trainer", "trainer4", "Trainer2026")]:
        add_employee(db, *e)
    for name, inten, descr in [
            ("Йога", "Низкая", "Хатха-йога для всех уровней подготовки"),
            ("Пилатес", "Низкая", "Укрепление мышц кора, осанка"),
            ("Стретчинг", "Низкая", "Растяжка и гибкость"),
            ("Функциональный тренинг", "Высокая", "Упражнения с собственным весом и оборудованием"),
            ("Сайкл", "Высокая", "Интервальная тренировка на велотренажёрах"),
            ("Зумба", "Средняя", "Танцевальная фитнес-программа"),
            ("Силовая аэробика", "Средняя", "Аэробика с отягощениями"),
            ("Аквааэробика", "Низкая", "Занятия в бассейне")]:
        save_activity(db, None, name, inten, descr)
    for name, cap in [("Зал групповых программ № 1", 25), ("Зал групповых программ № 2", 18),
                      ("Сайкл-студия", 16), ("Бассейн", 20)]:
        save_hall(db, None, name, cap)
    for name, days, visits, price, freeze in [
            ("Разовое посещение", 1, 1, 600, 0), ("8 занятий", 30, 8, 3200, 0),
            ("12 занятий", 45, 12, 4300, 7), ("Утренний безлимит, 1 месяц", 30, None, 2600, 0),
            ("Безлимит, 1 месяц", 30, None, 3900, 7), ("Безлимит, 3 месяца", 90, None, 9900, 14),
            ("Безлимит, 12 месяцев", 365, None, 29900, 30)]:
        save_membership_type(db, None, name, days, visits, price, freeze)
    for name, unit, price in [
            ("Персональная тренировка", "занятие", 2500), ("Массаж спины, 30 мин", "сеанс", 1800),
            ("Солярий, 10 мин", "сеанс", 300), ("Аренда шкафчика на месяц", "мес.", 800),
            ("Аренда полотенца", "шт", 150), ("Фитнес-тестирование", "услуга", 1200),
            ("Протеиновый коктейль", "шт", 350), ("Сауна, 1 час", "час", 700)]:
        save_service(db, None, name, unit, price)

    act = {r["name"]: r["id"] for r in get_activities(db)}
    hall = {r["name"]: r["id"] for r in get_halls(db)}
    mtypes = {r["name"]: r for r in get_membership_types(db)}
    services = get_services(db)
    h1, h2, cyc, pool = (hall["Зал групповых программ № 1"], hall["Зал групповых программ № 2"],
                         hall["Сайкл-студия"], hall["Бассейн"])
    # Недельный шаблон: день недели (1 = Пн), время, направление, зал, тренер, мест
    template = [
        (1, "08:00", "Йога", h2, 6, 16), (1, "18:00", "Функциональный тренинг", h1, 5, 20),
        (1, "19:00", "Сайкл", cyc, 7, 16), (1, "20:00", "Пилатес", h2, 6, 16),
        (2, "09:00", "Аквааэробика", pool, 4, 18), (2, "18:30", "Зумба", h1, 4, 24),
        (2, "19:30", "Стретчинг", h2, 6, 16), (2, "20:00", "Функциональный тренинг", h1, 5, 20),
        (3, "08:00", "Сайкл", cyc, 7, 16), (3, "18:00", "Силовая аэробика", h1, 4, 22),
        (3, "19:00", "Йога", h2, 6, 16), (3, "20:00", "Сайкл", cyc, 7, 16),
        (4, "09:00", "Пилатес", h2, 6, 16), (4, "18:00", "Функциональный тренинг", h1, 5, 20),
        (4, "19:00", "Аквааэробика", pool, 4, 18), (4, "20:00", "Зумба", h1, 4, 24),
        (5, "08:00", "Йога", h2, 6, 16), (5, "18:30", "Сайкл", cyc, 7, 16),
        (5, "19:30", "Силовая аэробика", h1, 4, 22),
        (6, "10:00", "Функциональный тренинг", h1, 5, 20), (6, "11:00", "Стретчинг", h2, 6, 16),
        (6, "12:00", "Аквааэробика", pool, 4, 18), (7, "11:00", "Йога", h2, 6, 16),
        (7, "12:00", "Зумба", h1, 4, 24)]

    rnd = random.Random(2026)
    first_m = ["Алексей", "Дмитрий", "Сергей", "Андрей", "Максим", "Иван", "Михаил", "Артём",
               "Павел", "Никита", "Егор", "Роман"]
    first_f = ["Ольга", "Наталья", "Екатерина", "Татьяна", "Юлия", "Светлана", "Анна", "Мария",
               "Ксения", "Виктория", "Елена", "Полина", "Дарья", "Алина"]
    last = [("Иванов", "Иванова"), ("Смирнов", "Смирнова"), ("Кузнецов", "Кузнецова"),
            ("Попов", "Попова"), ("Соколов", "Соколова"), ("Лебедев", "Лебедева"),
            ("Новиков", "Новикова"), ("Морозов", "Морозова"), ("Егоров", "Егорова"),
            ("Павлов", "Павлова"), ("Козлов", "Козлова"), ("Степанов", "Степанова"),
            ("Орлов", "Орлова"), ("Андреев", "Андреева"), ("Макаров", "Макарова")]
    mid = ["Александров", "Сергеев", "Викторов", "Николаев", "Андреев", "Петров", "Игорев"]
    today = datetime.date.today()
    start = today - datetime.timedelta(days=75)
    clients = []
    for _ in range(48):
        fem = rnd.random() < 0.65
        f = rnd.choice(first_f if fem else first_m)
        sur = rnd.choice(last)[1 if fem else 0]
        m = rnd.choice(mid) + ("на" if fem else "ич")
        born = datetime.date(rnd.randint(1972, 2006), rnd.randint(1, 12), rnd.randint(1, 28))
        cid = None
        while cid is None:
            try:
                cid = _save(db, "clients", None, {
                    "full_name": "{} {} {}".format(sur, f, m),
                    "phone": "+7 (9{:02d}) {:03d}-{:02d}-{:02d}".format(
                        rnd.randint(0, 99), rnd.randint(100, 999), rnd.randint(10, 99),
                        rnd.randint(10, 99)),
                    "email": rnd.choice([None, None, "client{}@mail.ru".format(rnd.randint(10, 9999))]),
                    "birth_date": born, "gender": "Ж" if fem else "М",
                    "created_at": start - datetime.timedelta(days=rnd.randint(0, 400))})
            except DbError:
                pass
        clients.append(cid)
    managers = [2, 3]
    weights = [("Разовое посещение", 1), ("8 занятий", 4), ("12 занятий", 3),
               ("Утренний безлимит, 1 месяц", 1), ("Безлимит, 1 месяц", 5),
               ("Безлимит, 3 месяца", 3), ("Безлимит, 12 месяцев", 1)]
    pool_types = [n for n, w in weights for _ in range(w)]
    activity_fans = {cid: rnd.sample(list(act), 3) for cid in clients}

    day = start
    while day <= today + datetime.timedelta(days=6):
        past = day < today
        # 1) продажи абонементов (только до сегодняшнего дня)
        if day <= today:
            for cid in clients:
                has = db.value("SELECT count(*) FROM memberships WHERE client_id = ? AND "
                               "status = 'Активен' AND end_date >= ? AND "
                               "coalesce(visits_left, 1) > 0", (cid, day))
                if not has and rnd.random() < (0.35 if day == start else 0.06):
                    t = mtypes[rnd.choice(pool_types)]
                    if t["name"] == "Утренний безлимит, 1 месяц" and rnd.random() < 0.5:
                        t = mtypes["Безлимит, 1 месяц"]
                    mid_ = sell_membership(db, cid, t["id"], day, rnd.choice(managers), day)
                    r = rnd.random()
                    if r < 0.9 or (today - day).days > 25:
                        add_payment(db, mid_, t["price"], rnd.choice(PAY_METHODS),
                                    rnd.choice(managers), day)
                    elif r < 0.96:
                        add_payment(db, mid_, round(t["price"] / 2), rnd.choice(PAY_METHODS),
                                    rnd.choice(managers), day)
            # заморозки
            if rnd.random() < 0.06:
                m = db.query_one(
                    "SELECT m.id FROM memberships m JOIN membership_types t ON t.id = m.type_id "
                    "WHERE t.freeze_days > 0 AND m.freeze_used = 0 AND m.status = 'Активен' "
                    "AND m.start_date <= ? AND m.end_date >= ? ORDER BY random() LIMIT 1",
                    (day, day + datetime.timedelta(days=10)))
                if m:
                    try:
                        freeze_membership(db, m["id"], day + datetime.timedelta(days=1),
                                          rnd.choice([5, 7]), day)
                    except DbError:
                        pass
        # 2) занятия по шаблону
        for wd, time_, aname, hid, trainer, places in template:
            if day.isoweekday() != wd:
                continue
            sid = save_class(db, None, act[aname], trainer, hid, day, time_,
                             rnd.choice([55, 60]) if aname != "Сайкл" else 45, places, start)
            if past and rnd.random() < 0.02:
                cancel_class(db, sid)
                continue
            # запись клиентов (накануне занятия)
            book_day = min(day, today) if day >= today else day
            fans = [c for c in clients if aname in activity_fans[c]]
            others = [c for c in clients if c not in fans]
            cand = rnd.sample(fans, len(fans)) + rnd.sample(others, min(6, len(others)))
            target = int(places * rnd.uniform(0.35, 0.95 if day < today else 0.6))
            n = 0
            for cid in cand:
                if n >= target:
                    break
                try:
                    book_client(db, sid, cid, book_day)
                    n += 1
                except DbError:
                    pass
            bks = get_bookings(db, sid)
            if past:
                for b in bks:
                    if b["status"] == "Записан" and rnd.random() < 0.08:
                        cancel_booking(db, b["id"], day)
                for b in get_bookings(db, sid):
                    if b["status"] == "Записан":
                        mark_attendance(db, b["id"], rnd.random() < 0.87, day)
                finish_class(db, sid, day)
        # 3) дополнительные услуги
        if day <= today:
            for _ in range(rnd.randint(1, 5)):
                v = rnd.choice(services)
                sell_service(db, rnd.choice(clients), v["id"],
                             rnd.choice([1, 1, 1, 2]) if v["price"] < 1000 else 1,
                             rnd.choice(PAY_METHODS), rnd.choice(managers), day)
        day += datetime.timedelta(days=1)
    db.user = "system"


# Общие элементы интерфейса: форматирование, таблицы, диалоги, экспорт. (common.py)


ROLE_NAMES = {
    "admin": "Администратор",
    "manager": "Менеджер",
    "trainer": "Тренер",
}

APP_TITLE = "ИС «Фитнес-клуб: абонементы, расписание, услуги»"
CLUB_NAME = "ФитнесКлуб"

STYLE = """
QWidget { font-size: 10pt; }
QPushButton { padding: 5px 14px; border-radius: 4px; border: 1px solid #c9bfdc;
              background: #f7f4fb; }
QPushButton:hover { background: #ede6f7; }
QPushButton#primary { background: #6a3fb5; color: white; border: none; }
QPushButton#primary:hover { background: #7c52c8; }
QPushButton#danger { color: #b3261e; }
QTableWidget { gridline-color: #e2dcec; selection-background-color: #d9cdf1;
               selection-color: black; border: 1px solid #d8d0e6; }
QHeaderView::section { background: #efeaf7; padding: 5px; border: none;
                       border-right: 1px solid #ddd5ea; border-bottom: 2px solid #6a3fb5;
                       font-weight: bold; color: #3b2470; }
QTabBar::tab { padding: 6px 16px; }
QTabBar::tab:selected { color: #6a3fb5; font-weight: bold; }
QLabel#title { font-size: 14pt; font-weight: bold; color: #6a3fb5; }
QLabel#pageTitle { font-size: 16pt; font-weight: bold; color: #3b2470; }
QLabel#hint { color: #6b6478; }
QFrame#sidebar { background: #2d1b4e; }
QFrame#sidebar QLabel { color: #ffffff; }
QLabel#logo { font-size: 17pt; font-weight: bold; color: #4dd0c1; padding: 14px 10px 2px 16px; }
QLabel#logoSub { color: #b9a9d9; padding: 0 10px 12px 16px; font-size: 9pt; }
QLabel#userBox { color: #d8ccf0; padding: 10px 16px; font-size: 9pt; }
QListWidget#nav { background: transparent; border: none; color: #e9e2f7; font-size: 11pt;
                  outline: 0; }
QListWidget#nav::item { padding: 10px 16px; border-left: 4px solid transparent; }
QListWidget#nav::item:hover { background: #3b2766; }
QListWidget#nav::item:selected { background: #46307a; color: #ffffff;
                                 border-left: 4px solid #26a69a; }
QFrame#header { background: #ffffff; border-bottom: 1px solid #e0d8ee; }
QGroupBox { font-weight: bold; color: #3b2470; border: 1px solid #d8d0e6; border-radius: 6px;
            margin-top: 12px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
"""



# Форматирование значений


def fmt(value):
    """Преобразует значение из БД в строку для отображения."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, decimal.Decimal):
        if value == value.to_integral_value():
            return "{:,.0f}".format(value).replace(",", " ")
        return "{:,.2f}".format(value).replace(",", " ")
    if isinstance(value, float):
        if value == int(value):
            return "{:,.0f}".format(value).replace(",", " ")
        return "{:,.2f}".format(value).replace(",", " ")
    if isinstance(value, datetime.datetime):
        return value.strftime("%d.%m.%Y %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%d.%m.%Y")
    return str(value)


def is_number(value):
    return isinstance(value, (int, float, decimal.Decimal)) and not isinstance(value, bool)


def to_qdate(value):
    return QDate(value.year, value.month, value.day)



# Сообщения


def show_error(parent, text):
    QMessageBox.critical(parent, "Ошибка", str(text))


def show_info(parent, text):
    QMessageBox.information(parent, APP_TITLE, text)


def confirm(parent, text):
    return QMessageBox.question(parent, "Подтверждение", text,
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes



# Таблицы


class NumericItem(QTableWidgetItem):
    """Ячейка, сортируемая по числовому значению, а не по тексту."""

    def __lt__(self, other):
        a, b = self.data(Qt.UserRole + 1), other.data(Qt.UserRole + 1)
        if a is not None and b is not None:
            return a < b
        return super().__lt__(other)


def make_table():
    table = QTableWidget()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def fill_table(table, headers, rows, columns=None, key_column=0, highlight=None):
    """Заполняет QTableWidget.

    headers   — заголовки отображаемых столбцов;
    columns   — индексы столбцов строки, выводимых в таблицу (по умолчанию все);
    key_column — индекс значения, сохраняемого в Qt.UserRole первой ячейки
                 (обычно первичный ключ записи);
    highlight — функция row -> QColor | None для подсветки строк.
    """
    columns = list(range(len(headers))) if columns is None else columns
    table.setSortingEnabled(False)
    table.clear()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        color = highlight(row) if highlight else None
        for c, col in enumerate(columns):
            value = row[col]
            item = NumericItem(fmt(value))
            if is_number(value):
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                item.setData(Qt.UserRole + 1, float(value))
            if c == 0:
                item.setData(Qt.UserRole, row[key_column] if key_column is not None else r)
            if color is not None:
                item.setBackground(color)
            table.setItem(r, c, item)
    table.resizeColumnsToContents()
    for c in range(table.columnCount()):
        if table.columnWidth(c) > 380:
            table.setColumnWidth(c, 380)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    table.setSortingEnabled(True)


def selected_key(table):
    """Возвращает ключ (Qt.UserRole) выбранной строки или None."""
    row = table.currentRow()
    if row < 0 or not table.selectionModel().hasSelection():
        return None
    item = table.item(row, 0)
    return item.data(Qt.UserRole) if item else None


def table_rows(table):
    """Текущее содержимое таблицы (для экспорта)."""
    headers = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
    rows = []
    for r in range(table.rowCount()):
        rows.append([table.item(r, c).text() if table.item(r, c) else ""
                     for c in range(table.columnCount())])
    return headers, rows


WARN_COLOR = QColor("#fff3cd")
BAD_COLOR = QColor("#f8d7da")
GOOD_COLOR = QColor("#e0f2f1")
INFO_COLOR = QColor("#ede7f6")



# Поля ввода


def make_date_edit(value=None):
    edit = QDateEdit()
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("dd.MM.yyyy")
    edit.setDate(to_qdate(value) if value else QDate.currentDate())
    return edit


class PeriodWidget(QWidget):
    """Пара полей «с … по …» для выбора периода."""

    def __init__(self, days_back=90, days_forward=0, parent=None):
        super().__init__(parent)
        today = datetime.date.today()
        self.date_from = make_date_edit(today - datetime.timedelta(days=days_back))
        self.date_to = make_date_edit(today + datetime.timedelta(days=days_forward))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel("Период с"))
        lay.addWidget(self.date_from)
        lay.addWidget(QLabel("по"))
        lay.addWidget(self.date_to)

    def period(self):
        return self.date_from.date().toPyDate(), self.date_to.date().toPyDate()


class FormDialog(QDialog):
    """Универсальная форма ввода, строящаяся по описанию полей.

    Каждое поле — словарь с ключами:
      key, label, type ('text', 'password', 'int', 'float', 'date', 'combo',
      'check', 'memo'), value, required, items [(текст, данные)], min, max,
      decimals, placeholder.
    """

    def __init__(self, title, fields, parent=None, validator=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self.fields = fields
        self.validator = validator
        self.widgets = {}
        form = QFormLayout()
        for f in fields:
            w = self._make_widget(f)
            self.widgets[f["key"]] = w
            label = f["label"] + (" *" if f.get("required") else "")
            form.addRow(label, w)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Сохранить")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        note = QLabel("* — обязательные поля")
        note.setStyleSheet("color: gray;")
        lay.addWidget(note)
        lay.addWidget(buttons)

    @staticmethod
    def _make_widget(f):
        t = f.get("type", "text")
        v = f.get("value")
        if t in ("text", "password"):
            w = QLineEdit("" if v is None else str(v))
            if t == "password":
                w.setEchoMode(QLineEdit.Password)
            if f.get("placeholder"):
                w.setPlaceholderText(f["placeholder"])
            if f.get("max"):
                w.setMaxLength(f["max"])
        elif t == "int":
            w = QSpinBox()
            w.setRange(f.get("min", 0), f.get("max", 10 ** 9))
            w.setValue(int(v) if v is not None else f.get("min", 0))
        elif t == "float":
            w = QDoubleSpinBox()
            w.setDecimals(f.get("decimals", 2))
            w.setRange(f.get("min", 0), f.get("max", 10 ** 9))
            w.setGroupSeparatorShown(True)
            w.setValue(float(v) if v is not None else f.get("min", 0))
        elif t == "date":
            w = make_date_edit(v)
        elif t == "combo":
            w = QComboBox()
            for text, data in f.get("items", []):
                w.addItem(text, data)
            if v is not None:
                idx = w.findData(v)
                if idx >= 0:
                    w.setCurrentIndex(idx)
        elif t == "check":
            w = QCheckBox()
            w.setChecked(bool(v) if v is not None else True)
        elif t == "memo":
            w = QPlainTextEdit("" if v is None else str(v))
            w.setFixedHeight(70)
        else:
            raise ValueError("Неизвестный тип поля: " + t)
        return w

    def values(self):
        result = {}
        for f in self.fields:
            w = self.widgets[f["key"]]
            t = f.get("type", "text")
            if t in ("text", "password"):
                result[f["key"]] = w.text().strip()
            elif t in ("int", "float"):
                result[f["key"]] = w.value()
            elif t == "date":
                result[f["key"]] = w.date().toPyDate()
            elif t == "combo":
                result[f["key"]] = w.currentData()
            elif t == "check":
                result[f["key"]] = w.isChecked()
            elif t == "memo":
                result[f["key"]] = w.toPlainText().strip()
        return result

    def _on_accept(self):
        vals = self.values()
        for f in self.fields:
            if f.get("required") and vals[f["key"]] in ("", None):
                show_error(self, "Заполните поле «{}»".format(f["label"]))
                self.widgets[f["key"]].setFocus()
                return
        if self.validator:
            message = self.validator(vals)
            if message:
                show_error(self, message)
                return
        self.accept()



# Экспорт


def export_csv(parent, headers, rows, default_name="report.csv"):
    path, _ = QFileDialog.getSaveFileName(parent, "Сохранить в CSV", default_name,
                                          "CSV (*.csv)")
    if not path:
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(headers)
        writer.writerows(rows)
    show_info(parent, "Файл сохранён:\n" + path)


def export_pdf(parent, title, subtitle, headers, rows, default_name="report.pdf"):
    path, _ = QFileDialog.getSaveFileName(parent, "Сохранить в PDF", default_name,
                                          "PDF (*.pdf)")
    if not path:
        return
    head = "".join("<th>{}</th>".format(html.escape(h)) for h in headers)
    body = "".join(
        "<tr>" + "".join("<td>{}</td>".format(html.escape(str(c))) for c in r) + "</tr>"
        for r in rows)
    doc_html = """
    <html><body style="font-family: 'Times New Roman'; font-size: 10pt;">
    <p align="center"><b>{app}</b></p>
    <h3 align="center">{title}</h3>
    <p align="center">{subtitle}</p>
    <table border="1" cellspacing="0" cellpadding="4" width="100%">
      <tr style="background:#e0e0e0">{head}</tr>{body}
    </table>
    <p>Сформировано: {now}</p>
    </body></html>""".format(app=html.escape(APP_TITLE), title=html.escape(title),
                             subtitle=html.escape(subtitle), head=head, body=body,
                             now=datetime.datetime.now().strftime("%d.%m.%Y %H:%M"))
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(path)
    printer.setPageOrientation(QPageLayout.Landscape)
    doc = QTextDocument()
    doc.setHtml(doc_html)
    doc.print_(printer)
    show_info(parent, "Отчёт сохранён:\n" + path)


# Окно авторизации пользователя. 


class LoginDialog(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = None
        self.setWindowTitle("Вход в систему")
        self.setFixedWidth(420)

        band = QFrame()
        band.setObjectName("sidebar")
        bl = QVBoxLayout(band)
        bl.setContentsMargins(0, 6, 0, 6)
        logo = QLabel(CLUB_NAME)
        logo.setObjectName("logo")
        logo.setAlignment(Qt.AlignCenter)
        sub = QLabel("Абонементы · Расписание · Услуги")
        sub.setObjectName("logoSub")
        sub.setAlignment(Qt.AlignCenter)
        bl.addWidget(logo)
        bl.addWidget(sub)

        self.login_edit = QLineEdit()
        self.login_edit.setPlaceholderText("например, manager1")
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.message = QLabel("")
        self.message.setObjectName("error")
        self.message.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Логин:", self.login_edit)
        form.addRow("Пароль:", self.password_edit)

        btn = QPushButton("Войти")
        btn.setObjectName("primary")
        btn.setDefault(True)
        btn.clicked.connect(self.handle_login)
        self.password_edit.returnPressed.connect(self.handle_login)

        body = QVBoxLayout()
        body.setContentsMargins(24, 16, 24, 20)
        body.addLayout(form)
        body.addWidget(self.message)
        body.addWidget(btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(band)
        lay.addLayout(body)

    def handle_login(self):
        login = self.login_edit.text().strip()
        password = self.password_edit.text()
        if not login or not password:
            self.message.setText("Введите логин и пароль")
            return
        try:
            row = repo.authenticate(self.db, login, password)
        except DbError as exc:
            self.message.setText(str(exc))
            return
        ok, emp_id, full_name, role, message = row
        if not ok:
            self.message.setText(message)
            self.password_edit.clear()
            self.password_edit.setFocus()
            return
        self.user = {"id": emp_id, "full_name": full_name, "role": role,
                     "role_name": ROLE_NAMES.get(role, role), "login": login.lower()}
        self.accept()


# Раздел «Расписание»: занятия, запись клиентов, отметка посещений. 


CLASS_HEADERS = ["Код", "Дата", "День", "Время", "Направление", "Тренер", "Зал", "Мест",
                 "Записано", "Свободно", "Посетили", "Статус"]
BOOKING_HEADERS = ["Код", "Клиент", "Телефон", "Абонемент", "Тип абонемента",
                   "Осталось посещений", "Статус записи", "Записан"]
BOOKING_COLORS = {"Посетил": GOOD_COLOR, "Не пришёл": WARN_COLOR, "Отменена": BAD_COLOR}


class ScheduleTab(QWidget):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = user
        role = user["role"]
        self.can_edit = role in ("admin", "manager")
        self.can_mark = role in ("admin", "trainer")
        self.rows = []
        self.bookings = []

        # --- фильтры
        self.period = PeriodWidget(days_back=0, days_forward=6)
        self.activity = QComboBox()
        self.trainer = QComboBox()
        self.hall = QComboBox()
        btn = QPushButton("Обновить")
        btn.clicked.connect(self.refresh)
        filters = QHBoxLayout()
        filters.addWidget(self.period)
        for text, w in (("Направление", self.activity), ("Тренер", self.trainer),
                        ("Зал", self.hall)):
            filters.addWidget(QLabel(text))
            filters.addWidget(w)
        filters.addStretch()
        filters.addWidget(btn)
        self._fill_filters()

        # --- занятия
        self.table = make_table()
        self.table.itemSelectionChanged.connect(self.load_bookings)
        cb = QHBoxLayout()
        if self.can_edit:
            b = QPushButton("Новое занятие")
            b.setObjectName("primary")
            b.clicked.connect(self.add_class)
            cb.addWidget(b)
            for text, slot in (("Изменить", self.edit_class), ("Отменить занятие", self.cancel_class)):
                b = QPushButton(text)
                b.clicked.connect(slot)
                cb.addWidget(b)
            self.table.doubleClicked.connect(self.edit_class)
        cb.addStretch()
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        cb.addWidget(self.summary)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.table)
        tl.addLayout(cb)

        # --- записи на выбранное занятие
        box = QGroupBox("Записи на занятие")
        self.caption = QLabel("Выберите занятие в расписании")
        self.caption.setObjectName("hint")
        self.b_table = make_table()
        bb = QHBoxLayout()
        if self.can_edit:
            b = QPushButton("Записать клиента")
            b.setObjectName("primary")
            b.clicked.connect(self.book)
            bb.addWidget(b)
            b = QPushButton("Отменить запись")
            b.clicked.connect(self.cancel_booking)
            bb.addWidget(b)
        if self.can_mark:
            for text, slot in (("Пришёл", lambda: self.mark(True)),
                               ("Не пришёл", lambda: self.mark(False)),
                               ("Завершить занятие", self.finish)):
                b = QPushButton(text)
                b.clicked.connect(slot)
                bb.addWidget(b)
        bb.addStretch()
        bl = QVBoxLayout(box)
        bl.addWidget(self.caption)
        bl.addWidget(self.b_table)
        bl.addLayout(bb)

        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(box)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(filters)
        lay.addWidget(split)

    def _fill_filters(self):
        try:
            acts = repo.get_activities(self.db)
            trainers = repo.get_trainers(self.db)
            halls = repo.get_halls(self.db)
        except DbError as exc:
            show_error(self, exc)
            return
        for combo, items in ((self.activity, acts), (self.trainer, trainers),
                             (self.hall, halls)):
            combo.addItem("Все", None)
            for r in items:
                combo.addItem(r[1], r["id"])
        if self.user["role"] == "trainer":
            idx = self.trainer.findData(self.user["id"])
            if idx >= 0:
                self.trainer.setCurrentIndex(idx)
        for combo in (self.activity, self.trainer, self.hall):
            combo.currentIndexChanged.connect(self.refresh)

    def refresh(self):
        keep = selected_key(self.table)
        d_from, d_to = self.period.period()
        try:
            self.rows = repo.get_schedule(self.db, d_from, d_to, self.activity.currentData(),
                                          self.trainer.currentData(), self.hall.currentData())
        except DbError as exc:
            show_error(self, exc)
            return

        def color(r):
            if r["status"] == "Отменено":
                return BAD_COLOR
            if r["status"] == "Проведено":
                return INFO_COLOR
            if r["free"] <= 0:
                return WARN_COLOR
            return None
        fill_table(self.table, CLASS_HEADERS, self.rows, columns=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
                                                                  10, 11], highlight=color)
        active = [r for r in self.rows if r["status"] != "Отменено"]
        self.summary.setText("Занятий: {}   Записей: {}   Свободных мест: {}".format(
            len(active), sum(r["booked"] for r in active),
            sum(r["free"] for r in active if r["status"] == "Запланировано")))
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.UserRole) == keep:
                self.table.selectRow(r)
                break
        self.load_bookings()

    def current(self):
        key = selected_key(self.table)
        return next((r for r in self.rows if r["id"] == key), None)

    def load_bookings(self):
        c = self.current()
        if c is None:
            self.bookings = []
            self.caption.setText("Выберите занятие в расписании")
            fill_table(self.b_table, BOOKING_HEADERS, [])
            return
        self.caption.setText("{} {} {} — {}, тренер {}, {}. Записано {} из {}, статус: {}".format(
            fmt(c["class_date"]), c["weekday"], c["start_time"], c["activity"], c["trainer"],
            c["hall"], c["booked"], c["max_places"], c["status"]))
        try:
            self.bookings = repo.get_bookings(self.db, c["id"])
        except DbError as exc:
            show_error(self, exc)
            return
        fill_table(self.b_table, BOOKING_HEADERS, self.bookings, columns=list(range(8)),
                   highlight=lambda r: BOOKING_COLORS.get(r["status"]))

    # --- занятия
    def _class_form(self, r=None):
        r = r or {}
        today = datetime.date.today()
        return [
            {"key": "activity", "label": "Направление", "type": "combo",
             "items": [(a["name"], a["id"]) for a in repo.get_activities(self.db, True)],
             "value": r.get("activity_id")},
            {"key": "trainer", "label": "Тренер", "type": "combo",
             "items": [(t["full_name"], t["id"]) for t in repo.get_trainers(self.db)],
             "value": r.get("trainer_id")},
            {"key": "hall", "label": "Зал", "type": "combo",
             "items": [("{} (до {} чел.)".format(h["name"], h["capacity"]), h["id"])
                       for h in repo.get_halls(self.db, True)], "value": r.get("hall_id")},
            {"key": "date", "label": "Дата", "type": "date",
             "value": r.get("class_date", today + datetime.timedelta(days=1))},
            {"key": "time", "label": "Время начала", "required": True,
             "value": r.get("start_time", "18:00"), "placeholder": "ЧЧ:ММ", "max": 5},
            {"key": "duration", "label": "Длительность, мин", "type": "int", "min": 30,
             "max": 180, "value": r.get("duration_min", 60)},
            {"key": "places", "label": "Количество мест", "type": "int", "min": 1, "max": 100,
             "value": r.get("max_places", 16)},
        ]

    def _save_class(self, class_id, title, r=None):
        try:
            fields = self._class_form(r)
        except DbError as exc:
            show_error(self, exc)
            return
        dlg = FormDialog(title, fields, self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.save_class(self.db, class_id, v["activity"], v["trainer"], v["hall"], v["date"],
                            v["time"], v["duration"], v["places"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def add_class(self):
        self._save_class(None, "Новое занятие")

    def edit_class(self):
        c = self.current()
        if c is None:
            show_error(self, "Выберите занятие")
            return
        self._save_class(c["id"], "Изменение занятия", c)

    def cancel_class(self):
        c = self.current()
        if c is None:
            show_error(self, "Выберите занятие")
            return
        if not confirm(self, "Отменить занятие «{}» {} {}? Все записи клиентов будут "
                             "отменены.".format(c["activity"], fmt(c["class_date"]),
                                                c["start_time"])):
            return
        try:
            repo.cancel_class(self.db, c["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    # --- записи
    def book(self):
        c = self.current()
        if c is None:
            show_error(self, "Выберите занятие")
            return
        try:
            clients = repo.get_clients(self.db, only_active=True)
        except DbError as exc:
            show_error(self, exc)
            return
        dlg = FormDialog("Запись на занятие", [
            {"key": "client", "label": "Клиент", "type": "combo",
             "items": [("{} — {}".format(k["full_name"], k["membership"] or "нет абонемента"),
                        k["id"]) for k in clients]}], self)
        if not dlg.exec_():
            return
        try:
            repo.book_client(self.db, c["id"], dlg.values()["client"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def _booking(self):
        key = selected_key(self.b_table)
        b = next((r for r in self.bookings if r["id"] == key), None)
        if b is None:
            show_error(self, "Выберите запись клиента")
        return b

    def cancel_booking(self):
        b = self._booking()
        if b is None:
            return
        try:
            repo.cancel_booking(self.db, b["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def mark(self, visited):
        b = self._booking()
        if b is None:
            return
        try:
            repo.mark_attendance(self.db, b["id"], visited)
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def finish(self):
        c = self.current()
        if c is None:
            show_error(self, "Выберите занятие")
            return
        if not confirm(self, "Завершить занятие? Клиенты без отметки будут считаться "
                             "не пришедшими."):
            return
        try:
            repo.finish_class(self.db, c["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()


# Раздел «Клиенты и абонементы»: клиенты, продажа, оплата и заморозка абонементов. 


CLIENT_HEADERS = ["Код", "ФИО", "Телефон", "E-mail", "Дата рождения", "Пол",
                  "Действующий абонемент", "Посещений", "Клиент с", "Активен"]
M_HEADERS = ["Код", "№ абонемента", "Тип", "Продан", "Начало", "Окончание",
             "Осталось посещений", "Состояние", "Стоимость, руб.", "Оплачено, руб.",
             "Долг, руб.", "Заморозка, дн."]
V_HEADERS = ["Код", "Дата", "Время", "Направление", "Тренер", "Зал", "Абонемент", "Статус"]
STATE_COLORS = {"Действует": GOOD_COLOR, "Заморожен": INFO_COLOR, "Аннулирован": BAD_COLOR}


class ClientsTab(QWidget):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = user
        self.clients = []
        self.memberships = []

        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по ФИО или телефону")
        self.search.textChanged.connect(self.refresh)
        self.table = make_table()
        self.table.itemSelectionChanged.connect(self.load_details)
        self.table.doubleClicked.connect(self.edit_client)
        cb = QHBoxLayout()
        b = QPushButton("Новый клиент")
        b.setObjectName("primary")
        b.clicked.connect(self.add_client)
        cb.addWidget(b)
        b = QPushButton("Изменить")
        b.clicked.connect(self.edit_client)
        cb.addWidget(b)
        cb.addStretch()
        self.count = QLabel()
        self.count.setObjectName("hint")
        cb.addWidget(self.count)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.search)
        tl.addWidget(self.table)
        tl.addLayout(cb)

        # --- абонементы и посещения выбранного клиента
        self.caption = QLabel("Выберите клиента")
        self.caption.setObjectName("title")
        self.details = QTabWidget()
        self.m_table = make_table()
        m_w = QWidget()
        ml = QVBoxLayout(m_w)
        ml.addWidget(self.m_table)
        mb = QHBoxLayout()
        b = QPushButton("Продать абонемент")
        b.setObjectName("primary")
        b.clicked.connect(self.sell)
        mb.addWidget(b)
        for text, slot in (("Принять оплату", self.pay), ("Заморозить", self.freeze),
                           ("Аннулировать", self.annul)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            mb.addWidget(b)
        mb.addStretch()
        ml.addLayout(mb)
        self.v_table = make_table()
        self.details.addTab(m_w, "Абонементы")
        self.details.addTab(self.v_table, "Посещения")
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(self.caption)
        bl.addWidget(self.details)

        split = QSplitter(Qt.Vertical)
        split.addWidget(top)
        split.addWidget(bottom)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    def refresh(self):
        keep = selected_key(self.table)
        try:
            self.clients = repo.get_clients(self.db, self.search.text().strip())
        except DbError as exc:
            show_error(self, exc)
            return
        fill_table(self.table, CLIENT_HEADERS, self.clients, list(range(10)),
                   highlight=lambda r: None if r["is_active"] else BAD_COLOR)
        self.count.setText("Клиентов: {}   С действующим абонементом: {}".format(
            len(self.clients), sum(1 for c in self.clients if c["membership"])))
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.UserRole) == keep:
                self.table.selectRow(r)
                break
        self.load_details()

    def client(self):
        key = selected_key(self.table)
        return next((c for c in self.clients if c["id"] == key), None)

    def load_details(self):
        c = self.client()
        if c is None:
            self.memberships = []
            self.caption.setText("Выберите клиента")
            fill_table(self.m_table, M_HEADERS, [])
            fill_table(self.v_table, V_HEADERS, [])
            return
        try:
            self.memberships = repo.get_memberships(self.db, c["id"])
            visits = repo.get_client_visits(self.db, c["id"])
        except DbError as exc:
            show_error(self, exc)
            return
        debt = sum(m["debt"] for m in self.memberships if m["status"] == "Активен")
        self.caption.setText("{}, {}{}".format(c["full_name"], c["phone"],
                                               "   Долг: {} руб.".format(fmt(debt)) if debt else ""))

        def color(m):
            if m["debt"] > 0.005 and m["status"] == "Активен":
                return WARN_COLOR
            return STATE_COLORS.get(m["state"])
        fill_table(self.m_table, M_HEADERS, self.memberships,
                   [0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], highlight=color)
        fill_table(self.v_table, V_HEADERS, visits, list(range(8)))

    # --- клиенты
    def _client_form(self, c=None):
        c = c or {}
        return [
            {"key": "name", "label": "ФИО", "required": True, "value": c.get("full_name")},
            {"key": "phone", "label": "Телефон", "required": True, "value": c.get("phone"),
             "placeholder": "+7 (912) 345-67-89"},
            {"key": "email", "label": "E-mail", "value": c.get("email")},
            {"key": "birth", "label": "Дата рождения", "type": "date",
             "value": c.get("birth_date") or datetime.date(2000, 1, 1)},
            {"key": "gender", "label": "Пол", "type": "combo",
             "items": [("Ж", "Ж"), ("М", "М")], "value": c.get("gender")},
            {"key": "active", "label": "Активен", "type": "check", "value": c.get("is_active", True)},
        ]

    def _save_client(self, cid, title, c=None):
        dlg = FormDialog(title, self._client_form(c), self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.save_client(self.db, cid, v["name"], v["phone"], v["email"], v["birth"],
                             v["gender"], v["active"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def add_client(self):
        self._save_client(None, "Новый клиент")

    def edit_client(self):
        c = self.client()
        if c is None:
            show_error(self, "Выберите клиента")
            return
        self._save_client(c["id"], "Изменение данных клиента", c)

    # --- абонементы
    def _membership(self):
        key = selected_key(self.m_table)
        m = next((r for r in self.memberships if r["id"] == key), None)
        if m is None:
            show_error(self, "Выберите абонемент")
        return m

    def sell(self):
        c = self.client()
        if c is None:
            show_error(self, "Выберите клиента")
            return
        types = repo.get_membership_types(self.db, True)
        dlg = FormDialog("Продажа абонемента — " + c["full_name"], [
            {"key": "type", "label": "Тип абонемента", "type": "combo",
             "items": [("{} — {} руб.".format(t["name"], fmt(t["price"])), t["id"])
                       for t in types]},
            {"key": "start", "label": "Дата начала", "type": "date",
             "value": datetime.date.today()},
            {"key": "pay", "label": "Оплачено сразу, руб.", "type": "float", "min": 0,
             "max": 10 ** 6, "value": 0},
            {"key": "method", "label": "Способ оплаты", "type": "combo",
             "items": [(m, m) for m in repo.PAY_METHODS]},
        ], self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            mid = repo.sell_membership(self.db, c["id"], v["type"], v["start"], self.user["id"])
            if v["pay"] > 0:
                repo.add_payment(self.db, mid, v["pay"], v["method"], self.user["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def pay(self):
        m = self._membership()
        if m is None:
            return
        if m["debt"] <= 0.005:
            show_error(self, "Абонемент оплачен полностью")
            return
        dlg = FormDialog("Оплата абонемента " + m["number"], [
            {"key": "amount", "label": "Сумма, руб.", "type": "float", "min": 0.01,
             "max": float(m["debt"]), "value": float(m["debt"])},
            {"key": "method", "label": "Способ оплаты", "type": "combo",
             "items": [(x, x) for x in repo.PAY_METHODS]}], self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.add_payment(self.db, m["id"], v["amount"], v["method"], self.user["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def freeze(self):
        m = self._membership()
        if m is None:
            return
        rest = m["freeze_days"] - m["freeze_used"]
        dlg = FormDialog("Заморозка абонемента {} (доступно {} дн.)".format(m["number"], rest), [
            {"key": "start", "label": "С даты", "type": "date",
             "value": datetime.date.today() + datetime.timedelta(days=1)},
            {"key": "days", "label": "Дней", "type": "int", "min": 1, "max": 365,
             "value": max(1, min(7, rest))}], self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.freeze_membership(self.db, m["id"], v["start"], v["days"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def annul(self):
        m = self._membership()
        if m is None:
            return
        if not confirm(self, "Аннулировать абонемент {}?".format(m["number"])):
            return
        try:
            repo.annul_membership(self.db, m["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()


# Раздел «Дополнительные услуги»: продажа услуг клиентам и журнал продаж. 


HEADERS = ["Код", "Дата", "Клиент", "Услуга", "Кол-во", "Ед.", "Цена, руб.", "Сумма, руб.",
           "Способ оплаты", "Продал"]


class ServicesTab(QWidget):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = user
        self.rows = []
        self.period = PeriodWidget(days_back=30)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Клиент или услуга")
        self.search.textChanged.connect(self.refresh)
        btn = QPushButton("Показать")
        btn.clicked.connect(self.refresh)
        top = QHBoxLayout()
        top.addWidget(self.period)
        top.addWidget(self.search, 1)
        top.addWidget(btn)
        self.table = make_table()
        bottom = QHBoxLayout()
        b = QPushButton("Продать услугу")
        b.setObjectName("primary")
        b.clicked.connect(self.sell)
        bottom.addWidget(b)
        b = QPushButton("Экспорт в CSV")
        b.clicked.connect(lambda: export_csv(self, *table_rows(self.table),
                                             default_name="uslugi.csv"))
        bottom.addWidget(b)
        bottom.addStretch()
        self.total = QLabel()
        self.total.setObjectName("hint")
        bottom.addWidget(self.total)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.table)
        lay.addLayout(bottom)

    def refresh(self):
        d_from, d_to = self.period.period()
        try:
            self.rows = repo.get_service_sales(self.db, d_from, d_to, self.search.text().strip())
        except DbError as exc:
            show_error(self, exc)
            return
        fill_table(self.table, HEADERS, self.rows)
        self.total.setText("Продаж: {}   Сумма: {} руб.".format(
            len(self.rows), fmt(sum(r["amount"] for r in self.rows))))

    def sell(self):
        try:
            clients = repo.get_clients(self.db, only_active=True)
            services = repo.get_services(self.db, True)
        except DbError as exc:
            show_error(self, exc)
            return
        dlg = FormDialog("Продажа дополнительной услуги", [
            {"key": "client", "label": "Клиент", "type": "combo",
             "items": [("{}, {}".format(c["full_name"], c["phone"]), c["id"]) for c in clients]},
            {"key": "service", "label": "Услуга", "type": "combo",
             "items": [("{} — {} руб./{}".format(s["name"], fmt(s["price"]), s["unit"]), s["id"])
                       for s in services]},
            {"key": "qty", "label": "Количество", "type": "int", "min": 1, "max": 100,
             "value": 1},
            {"key": "method", "label": "Способ оплаты", "type": "combo",
             "items": [(m, m) for m in repo.PAY_METHODS]}], self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.sell_service(self.db, v["client"], v["service"], v["qty"], v["method"],
                              self.user["id"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()


# Раздел «Справочники»: типы абонементов, направления, залы, дополнительные услуги. 


class CrudPanel(QWidget):
    """Универсальная панель «таблица + кнопки» для ведения справочника."""

    def __init__(self, db, headers, columns, loader, form, saver, editable=True,
                 inactive_flag=None):
        super().__init__()
        self.db = db
        self.headers, self.columns = headers, columns
        self.loader, self.form, self.saver = loader, form, saver
        self.inactive_flag = inactive_flag
        self.rows = []
        lay = QVBoxLayout(self)
        self.table = make_table()
        lay.addWidget(self.table)
        buttons = QHBoxLayout()
        if editable:
            self.table.doubleClicked.connect(self.edit)
            for text, slot in (("Добавить", self.add), ("Изменить", self.edit)):
                b = QPushButton(text)
                b.clicked.connect(slot)
                buttons.addWidget(b)
        else:
            buttons.addWidget(QLabel("Режим просмотра"))
        buttons.addStretch()
        self.count = QLabel()
        buttons.addWidget(self.count)
        lay.addLayout(buttons)

    def refresh(self):
        try:
            self.rows = self.loader()
        except DbError as exc:
            show_error(self, exc)
            return
        flag = self.inactive_flag
        fill_table(self.table, self.headers, self.rows, self.columns,
                   highlight=(lambda r: None if r[flag] else BAD_COLOR) if flag else None)
        self.count.setText("Записей: {}".format(len(self.rows)))

    def _open(self, row):
        try:
            fields = self.form(row)
        except DbError as exc:
            show_error(self, exc)
            return
        dlg = FormDialog("Новая запись" if row is None else "Изменение записи", fields, self)
        if not dlg.exec_():
            return
        try:
            self.saver(None if row is None else row["id"], dlg.values())
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def add(self):
        self._open(None)

    def edit(self):
        key = selected_key(self.table)
        row = next((r for r in self.rows if r["id"] == key), None)
        if row is None:
            show_error(self, "Выберите запись")
            return
        self._open(row)


class ReferencesTab(QWidget):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        is_admin = user["role"] == "admin"
        self.tabs = QTabWidget()

        def type_form(r):
            r = r or {}
            return [
                {"key": "name", "label": "Название", "required": True, "value": r.get("name")},
                {"key": "days", "label": "Срок действия, дней", "type": "int", "min": 1,
                 "max": 730, "value": r.get("duration_days", 30)},
                {"key": "visits", "label": "Посещений (0 — безлимит)", "type": "int", "min": 0,
                 "max": 500, "value": r.get("visits_limit") or 0},
                {"key": "price", "label": "Цена, руб.", "type": "float", "min": 1,
                 "max": 10 ** 6, "value": r.get("price", 3000)},
                {"key": "freeze", "label": "Дней заморозки", "type": "int", "min": 0,
                 "max": 180, "value": r.get("freeze_days", 0)},
                {"key": "active", "label": "В продаже", "type": "check",
                 "value": r.get("is_active", True)},
            ]
        self.tabs.addTab(CrudPanel(
            db, ["Код", "Тип абонемента", "Срок, дней", "Посещений", "Цена, руб.",
                 "Заморозка, дней", "В продаже"], list(range(7)),
            lambda: repo.get_membership_types(db), type_form,
            lambda i, v: repo.save_membership_type(db, i, v["name"], v["days"], v["visits"],
                                                   v["price"], v["freeze"], v["active"]),
            editable=is_admin, inactive_flag="is_active"), "Типы абонементов")

        def activity_form(r):
            r = r or {}
            return [
                {"key": "name", "label": "Направление", "required": True, "value": r.get("name")},
                {"key": "intensity", "label": "Интенсивность", "type": "combo",
                 "items": [(x, x) for x in repo.INTENSITY], "value": r.get("intensity", "Средняя")},
                {"key": "descr", "label": "Описание", "type": "memo",
                 "value": r.get("description")},
                {"key": "active", "label": "Проводится", "type": "check",
                 "value": r.get("is_active", True)},
            ]
        self.tabs.addTab(CrudPanel(
            db, ["Код", "Направление", "Интенсивность", "Описание", "Проводится"], None,
            lambda: repo.get_activities(db), activity_form,
            lambda i, v: repo.save_activity(db, i, v["name"], v["intensity"], v["descr"],
                                            v["active"]),
            editable=is_admin, inactive_flag="is_active"), "Направления занятий")

        def hall_form(r):
            r = r or {}
            return [
                {"key": "name", "label": "Название", "required": True, "value": r.get("name")},
                {"key": "capacity", "label": "Вместимость, чел.", "type": "int", "min": 1,
                 "max": 200, "value": r.get("capacity", 20)},
                {"key": "active", "label": "Используется", "type": "check",
                 "value": r.get("is_active", True)},
            ]
        self.tabs.addTab(CrudPanel(
            db, ["Код", "Зал", "Вместимость, чел.", "Используется"], None,
            lambda: repo.get_halls(db), hall_form,
            lambda i, v: repo.save_hall(db, i, v["name"], v["capacity"], v["active"]),
            editable=is_admin, inactive_flag="is_active"), "Залы")

        def service_form(r):
            r = r or {}
            return [
                {"key": "name", "label": "Наименование", "required": True, "value": r.get("name")},
                {"key": "unit", "label": "Единица", "value": r.get("unit", "шт")},
                {"key": "price", "label": "Цена, руб.", "type": "float", "min": 1,
                 "max": 10 ** 6, "value": r.get("price", 500)},
                {"key": "active", "label": "Оказывается", "type": "check",
                 "value": r.get("is_active", True)},
            ]
        self.tabs.addTab(CrudPanel(
            db, ["Код", "Услуга", "Единица", "Цена, руб.", "Оказывается"], None,
            lambda: repo.get_services(db), service_form,
            lambda i, v: repo.save_service(db, i, v["name"], v["unit"], v["price"], v["active"]),
            editable=is_admin, inactive_flag="is_active"), "Дополнительные услуги")

        self.tabs.currentChanged.connect(self.refresh)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tabs)

    def refresh(self):
        panel = self.tabs.currentWidget()
        if panel is not None:
            panel.refresh()


# Раздел «Отчёты»: аналитические отчёты с параметрами и экспортом. 


class ReportsTab(QWidget):
    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.title = ""
        self.subtitle = ""

        self.report = QComboBox()
        for key, (title, _sql, _h, _p) in repo.REPORTS.items():
            self.report.addItem(title, key)
        self.report.currentIndexChanged.connect(self._on_report_changed)
        self.period = PeriodWidget(days_back=30)
        btn = QPushButton("Сформировать")
        btn.setObjectName("primary")
        btn.clicked.connect(self.build)
        top = QHBoxLayout()
        top.addWidget(QLabel("Отчёт"))
        top.addWidget(self.report, 1)
        top.addWidget(self.period)
        top.addWidget(btn)

        self.caption = QLabel()
        self.caption.setObjectName("title")
        self.table = make_table()
        self.total = QLabel()

        bottom = QHBoxLayout()
        b_csv = QPushButton("Экспорт в CSV")
        b_csv.clicked.connect(lambda: export_csv(self, *table_rows(self.table),
                                                 default_name="otchet.csv"))
        b_pdf = QPushButton("Экспорт в PDF")
        b_pdf.clicked.connect(self.to_pdf)
        bottom.addWidget(self.total)
        bottom.addStretch()
        bottom.addWidget(b_csv)
        bottom.addWidget(b_pdf)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.caption)
        lay.addWidget(self.table)
        lay.addLayout(bottom)

    def refresh(self):
        pass  # отчёт формируется по кнопке

    def _on_report_changed(self):
        key = self.report.currentData()
        self.period.setEnabled(repo.REPORTS[key][3])

    def build(self):
        key = self.report.currentData()
        d_from, d_to = self.period.period()
        if d_from > d_to:
            show_error(self, "Начало периода позже его окончания")
            return
        try:
            title, headers, rows = repo.run_report(self.db, key, d_from, d_to)
        except DbError as exc:
            show_error(self, exc)
            return
        self.title = title
        self.subtitle = ("за период с {} по {}".format(fmt(d_from), fmt(d_to))
                         if repo.REPORTS[key][3] else "по состоянию на текущую дату")
        self.caption.setText("{} {}".format(title, self.subtitle))
        fill_table(self.table, headers, rows, key_column=None)
        # итоги по числовым столбцам с объёмами и суммами
        totals = []
        for c, h in enumerate(headers):
            if "руб." in h and rows \
                    and isinstance(rows[0][c], (int, float, decimal.Decimal)):
                totals.append("{}: {}".format(h, fmt(sum(r[c] for r in rows))))
        self.total.setText("Строк: {}   {}".format(len(rows), "   ".join(totals)))

    def to_pdf(self):
        if self.table.rowCount() == 0:
            show_error(self, "Сначала сформируйте отчёт")
            return
        headers, rows = table_rows(self.table)
        export_pdf(self, self.title, self.subtitle, headers, rows, default_name="otchet.pdf")


# Разделы администратора: «Пользователи» и «Журнал аудита». 


AUDIT_TABLES = ["memberships", "payments", "bookings", "schedule", "service_sales", "clients",
                "membership_types", "activity_types", "halls", "services", "employees"]


class UsersTab(QWidget):
    HEADERS = ["Код", "ФИО", "Должность", "Роль", "Логин", "Телефон", "Состояние",
               "Неудачных входов"]

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.user = user
        self.rows = []
        self.table = make_table()
        self.table.doubleClicked.connect(self.edit)
        buttons = QHBoxLayout()
        for text, slot in (("Добавить сотрудника", self.add), ("Изменить", self.edit),
                           ("Сбросить пароль", self.reset_password),
                           ("Заблокировать / разблокировать", self.toggle_block),
                           ("Уволить / восстановить", self.toggle_active)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch()
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addLayout(buttons)

    def refresh(self):
        try:
            self.rows = repo.get_employees(self.db)
        except DbError as exc:
            show_error(self, exc)
            return

        def color(r):
            if not r["is_active"]:
                return BAD_COLOR
            return WARN_COLOR if r["is_blocked"] else None

        fill_table(self.table, self.HEADERS, self.rows, list(range(8)), highlight=color)

    def _current(self):
        key = selected_key(self.table)
        return next((r for r in self.rows if r["id"] == key), None)

    def _roles(self):
        return [(r["name"], r["code"]) for r in repo.get_roles(self.db)]

    def add(self):
        fields = [
            {"key": "name", "label": "ФИО", "required": True, "max": 150},
            {"key": "position", "label": "Должность", "required": True, "max": 100},
            {"key": "phone", "label": "Телефон", "placeholder": "+7 (900) 000-00-00"},
            {"key": "role", "label": "Роль", "type": "combo", "items": self._roles()},
            {"key": "login", "label": "Логин", "required": True, "max": 50},
            {"key": "password", "label": "Пароль (не менее 8 символов, буквы и цифры)",
             "type": "password", "required": True},
        ]
        dlg = FormDialog("Новый сотрудник", fields, self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.add_employee(self.db, v["name"], v["position"], v["phone"], v["role"],
                              v["login"], v["password"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def edit(self):
        r = self._current()
        if r is None:
            return
        fields = [
            {"key": "name", "label": "ФИО", "required": True, "value": r["full_name"]},
            {"key": "position", "label": "Должность", "required": True, "value": r["position"]},
            {"key": "phone", "label": "Телефон", "value": r["phone"]},
            {"key": "role", "label": "Роль", "type": "combo", "items": self._roles(),
             "value": r["role_code"]},
        ]
        dlg = FormDialog("Сотрудник: " + r["login"], fields, self)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            repo.update_employee(self.db, r["id"], v["name"], v["position"], v["phone"], v["role"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def reset_password(self):
        r = self._current()
        if r is None:
            return
        fields = [{"key": "password", "label": "Новый пароль", "type": "password",
                   "required": True}]
        dlg = FormDialog("Сброс пароля: " + r["login"], fields, self)
        if not dlg.exec_():
            return
        try:
            repo.set_password(self.db, r["id"], dlg.values()["password"])
            show_info(self, "Пароль изменён, учётная запись разблокирована")
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def toggle_block(self):
        r = self._current()
        if r is None:
            return
        if r["id"] == self.user["id"]:
            show_error(self, "Нельзя заблокировать собственную учётную запись")
            return
        try:
            repo.set_employee_blocked(self.db, r["id"], not r["is_blocked"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()

    def toggle_active(self):
        r = self._current()
        if r is None:
            return
        text = ("Отметить сотрудника {} как уволенного? Он не сможет входить в систему."
                if r["is_active"] else "Восстановить сотрудника {}?").format(r["full_name"])
        if not confirm(self, text):
            return
        try:
            repo.set_employee_active(self.db, r["id"], not r["is_active"])
        except DbError as exc:
            show_error(self, exc)
        self.refresh()


class AuditTab(QWidget):
    HEADERS = ["Время", "Пользователь", "Таблица", "Операция", "Код записи"]

    def __init__(self, db, user, parent=None):
        super().__init__(parent)
        self.db = db
        self.rows = []
        self.period = PeriodWidget(days_back=7)
        self.table_name = QComboBox()
        self.table_name.addItem("Все таблицы", None)
        for t in AUDIT_TABLES:
            self.table_name.addItem(t, t)
        btn = QPushButton("Показать")
        btn.clicked.connect(self.refresh)
        top = QHBoxLayout()
        top.addWidget(self.period)
        top.addWidget(QLabel("Таблица"))
        top.addWidget(self.table_name)
        top.addStretch()
        top.addWidget(btn)
        self.table = make_table()
        self.table.doubleClicked.connect(self.details)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table)
        lay.addWidget(QLabel("Двойной щелчок по строке — подробности изменения. "
                             "Журнал защищён от изменения и удаления триггером."))

    def refresh(self):
        d_from, d_to = self.period.period()
        try:
            self.rows = repo.get_audit(self.db, d_from, d_to, self.table_name.currentData())
        except DbError as exc:
            show_error(self, exc)
            return
        fill_table(self.table, self.HEADERS, self.rows, list(range(5)), key_column=None)

    def details(self):
        idx = selected_key(self.table)
        if idx is None:
            return
        r = self.rows[idx]
        old = json.loads(r["old_data"]) if r["old_data"] else {}
        new = json.loads(r["new_data"]) if r["new_data"] else {}
        lines = []
        for k in sorted(set(old) | set(new)):
            if old.get(k) != new.get(k):
                lines.append("{}: {} → {}".format(k, old.get(k, "—"), new.get(k, "—")))
        QMessageBox.information(self, "Изменение в таблице " + r["table_name"],
                                "\n".join(lines) or "Нет изменённых полей")


# Главное окно приложения: боковое меню разделов, набор разделов зависит от роли. 


# Разделы бокового меню и доступ к ним по ролям
TABS = [
    ("Расписание",              ScheduleTab,   {"admin", "manager", "trainer"}),
    ("Клиенты и абонементы",    ClientsTab,    {"admin", "manager"}),
    ("Дополнительные услуги",   ServicesTab,   {"admin", "manager"}),
    ("Справочники",             ReferencesTab, {"admin", "manager", "trainer"}),
    ("Отчёты",                  ReportsTab,    {"admin", "manager"}),
    ("Пользователи",            UsersTab,      {"admin"}),
    ("Журнал аудита",           AuditTab,      {"admin"}),
]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]


class MainWindow(QMainWindow):
    def __init__(self, db, user):
        super().__init__()
        self.db = db
        self.user = user
        self.setWindowTitle("{} — {} ({})".format(APP_TITLE, user["full_name"], user["role_name"]))
        self.resize(1320, 780)

        # --- боковая панель
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(240)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        logo = QLabel(CLUB_NAME)
        logo.setObjectName("logo")
        sub = QLabel("информационная система")
        sub.setObjectName("logoSub")
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFocusPolicy(Qt.NoFocus)
        user_box = QLabel("{}\n{}".format(user["full_name"], user["role_name"]))
        user_box.setObjectName("userBox")
        user_box.setWordWrap(True)
        sl.addWidget(logo)
        sl.addWidget(sub)
        sl.addWidget(self.nav, 1)
        sl.addWidget(user_box)

        # --- заголовок раздела и страницы
        header = QFrame()
        header.setObjectName("header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 10, 20, 10)
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        today = datetime.date.today()
        date_label = QLabel("Сегодня: {} {} {} г.".format(today.day, MONTHS[today.month - 1],
                                                          today.year))
        date_label.setObjectName("hint")
        hl.addWidget(self.page_title)
        hl.addStretch()
        hl.addWidget(date_label)

        self.pages = QStackedWidget()
        for title, cls, roles in TABS:
            if user["role"] in roles:
                self.pages.addWidget(cls(db, user, self))
                QListWidgetItem(title, self.nav)
        self.nav.currentRowChanged.connect(self._on_page_changed)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(header)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.addWidget(self.pages)
        rl.addWidget(body, 1)

        central = QWidget()
        cl = QHBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(sidebar)
        cl.addWidget(right, 1)
        self.setCentralWidget(central)

        menu = self.menuBar().addMenu("Файл")
        act_pwd = QAction("Сменить пароль…", self)
        act_pwd.triggered.connect(self.change_password)
        menu.addAction(act_pwd)
        menu.addSeparator()
        act_exit = QAction("Выход", self)
        act_exit.triggered.connect(self.close)
        menu.addAction(act_exit)

        help_menu = self.menuBar().addMenu("Справка")
        act_about = QAction("О программе", self)
        act_about.triggered.connect(self.about)
        help_menu.addAction(act_about)

        self.nav.setCurrentRow(0)

    def _on_page_changed(self, index):
        self.pages.setCurrentIndex(index)
        item = self.nav.item(index)
        self.page_title.setText(item.text() if item else "")
        widget = self.pages.widget(index)
        if widget is not None and hasattr(widget, "refresh"):
            widget.refresh()

    def show_page(self, title):
        """Переход к разделу по его названию (возвращает виджет раздела)."""
        for i in range(self.nav.count()):
            if self.nav.item(i).text() == title:
                self.nav.setCurrentRow(i)
                return self.pages.widget(i)
        return None

    def change_password(self):
        fields = [
            {"key": "old", "label": "Текущий пароль", "type": "password", "required": True},
            {"key": "new", "label": "Новый пароль", "type": "password", "required": True},
            {"key": "new2", "label": "Повтор нового пароля", "type": "password", "required": True},
        ]

        def validate(v):
            if v["new"] != v["new2"]:
                return "Новый пароль и повтор не совпадают"
            return None

        dlg = FormDialog("Смена пароля", fields, self, validate)
        if not dlg.exec_():
            return
        v = dlg.values()
        try:
            ok = repo.authenticate(self.db, self.user["login"], v["old"])[0]
            if not ok:
                show_error(self, "Текущий пароль указан неверно")
                return
            repo.set_password(self.db, self.user["id"], v["new"])
            show_info(self, "Пароль успешно изменён")
        except DbError as exc:
            show_error(self, exc)

    def about(self):
        show_info(self, APP_TITLE + "\n\nКурсовая работа по дисциплине "
                  "«Системы управления базами данных».\nPython 3, PyQt5, SQLite.")


# Оформление: светлая и тёмная темы


LIGHT_STYLE = STYLE + """
QLabel#error { color: #c62828; }
"""

DARK_STYLE = """
QWidget { font-size: 10pt; }
QPushButton { padding: 5px 14px; border-radius: 4px; border: 1px solid #4b3f63;
              background: #2f2940; color: #ece6f7; }
QPushButton:hover { background: #3a3150; }
QPushButton#primary { background: #7c52c8; color: white; border: none; }
QPushButton#primary:hover { background: #8d66d6; }
QPushButton#danger { color: #ff8a80; }
QTableWidget { gridline-color: #3e3650; selection-background-color: #5b3fa0;
               selection-color: white; border: 1px solid #3e3650; }
QHeaderView::section { background: #2c2540; color: #e6dcfa; padding: 5px; border: none;
                       border-right: 1px solid #3e3650; border-bottom: 2px solid #26a69a;
                       font-weight: bold; }
QTabBar::tab { padding: 6px 16px; }
QTabBar::tab:selected { color: #4dd0c1; font-weight: bold; }
QLabel#title { font-size: 14pt; font-weight: bold; color: #b39ddb; }
QLabel#pageTitle { font-size: 16pt; font-weight: bold; color: #e6dcfa; }
QLabel#hint { color: #a59cb8; }
QLabel#error { color: #ff7b7b; }
QToolTip { color: #f0f0f0; background: #2b2b2b; border: 1px solid #555; }
QFrame#sidebar { background: #17102a; }
QFrame#sidebar QLabel { color: #ffffff; }
QLabel#logo { font-size: 17pt; font-weight: bold; color: #4dd0c1; padding: 14px 10px 2px 16px; }
QLabel#logoSub { color: #9d8fc0; padding: 0 10px 12px 16px; font-size: 9pt; }
QLabel#userBox { color: #c9bde6; padding: 10px 16px; font-size: 9pt; }
QListWidget#nav { background: transparent; border: none; color: #e1d8f3; font-size: 11pt;
                  outline: 0; }
QListWidget#nav::item { padding: 10px 16px; border-left: 4px solid transparent; }
QListWidget#nav::item:hover { background: #251a40; }
QListWidget#nav::item:selected { background: #33245a; color: #ffffff;
                                 border-left: 4px solid #26a69a; }
QFrame#header { background: #221d30; border-bottom: 1px solid #3e3650; }
QGroupBox { font-weight: bold; color: #d6c8f5; border: 1px solid #3e3650; border-radius: 6px;
            margin-top: 12px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
"""

# Цвета подсветки строк для двух тем: (светлая, тёмная)
ROW_COLORS = [(WARN_COLOR, "#fff3cd", "#5a4a12"),
              (BAD_COLOR, "#f8d7da", "#5c2328"),
              (GOOD_COLOR, "#e0f2f1", "#164a45"),
              (INFO_COLOR, "#ede7f6", "#3a2d5c")]


def system_is_dark(app):
    """Определяет, включена ли тёмная тема в системе."""
    if sys.platform == "darwin":
        try:
            import subprocess
            out = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                 capture_output=True, text=True, timeout=2).stdout
            return "dark" in out.lower()
        except Exception:
            pass
    try:
        return app.palette().color(QPalette.Window).lightness() < 128
    except Exception:
        return False


def make_palette(dark):
    p = QPalette()
    if dark:
        colors = {
            QPalette.Window: "#1c1826", QPalette.WindowText: "#e8e8e8",
            QPalette.Base: "#16131f", QPalette.AlternateBase: "#211c2e",
            QPalette.ToolTipBase: "#2b2b2b", QPalette.ToolTipText: "#f0f0f0",
            QPalette.Text: "#e8e8e8", QPalette.Button: "#2f2940",
            QPalette.ButtonText: "#e8e8e8", QPalette.BrightText: "#ff5555",
            QPalette.Highlight: "#5b3fa0", QPalette.HighlightedText: "#ffffff",
            QPalette.Link: "#4dd0c1", QPalette.PlaceholderText: "#9a9a9a",
        }
        disabled = "#7a7a7a"
    else:
        colors = {
            QPalette.Window: "#f6f4fa", QPalette.WindowText: "#000000",
            QPalette.Base: "#ffffff", QPalette.AlternateBase: "#faf8fd",
            QPalette.ToolTipBase: "#ffffdc", QPalette.ToolTipText: "#000000",
            QPalette.Text: "#000000", QPalette.Button: "#f7f4fb",
            QPalette.ButtonText: "#000000", QPalette.BrightText: "#c62828",
            QPalette.Highlight: "#d9cdf1", QPalette.HighlightedText: "#000000",
            QPalette.Link: "#6a3fb5", QPalette.PlaceholderText: "#8a8a8a",
        }
        disabled = "#9a9a9a"
    for role, color in colors.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(disabled))
    return p


def apply_theme(app, dark):
    app.setPalette(make_palette(dark))
    app.setStyleSheet(DARK_STYLE if dark else LIGHT_STYLE)
    for qcolor, light, dark_color in ROW_COLORS:
        qcolor.setNamedColor(dark_color if dark else light)


def initial_theme(app):
    """Сохранённый выбор пользователя, иначе — тема системы."""
    saved = QSettings("fitnessclub", "is").value("theme", "")
    if saved in ("dark", "light"):
        return saved == "dark"
    return system_is_dark(app)


def add_theme_menu(window, app):
    menu = window.menuBar().addMenu("Вид")

    def switch(dark):
        apply_theme(app, dark)
        QSettings("fitnessclub", "is").setValue("theme", "dark" if dark else "light")
        current = window.pages.currentWidget()
        if current is not None and hasattr(current, "refresh"):
            current.refresh()

    act_dark = QAction("Тёмная тема", window)
    act_dark.triggered.connect(lambda: switch(True))
    act_light = QAction("Светлая тема", window)
    act_light.triggered.connect(lambda: switch(False))
    act_auto = QAction("Как в системе", window)

    def auto():
        QSettings("fitnessclub", "is").remove("theme")
        apply_theme(app, system_is_dark(app))
        current = window.pages.currentWidget()
        if current is not None and hasattr(current, "refresh"):
            current.refresh()
    act_auto.triggered.connect(auto)
    menu.addAction(act_dark)
    menu.addAction(act_light)
    menu.addAction(act_auto)


# Пространство имён слоя доступа к данным
repo = sys.modules[__name__]



# Запуск программы


DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fitness.db")


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    dark = initial_theme(app)          # определяем до смены стиля
    app.setStyle("Fusion")
    apply_theme(app, dark)

    first_run = not os.path.exists(DB_PATH)
    if first_run:
        QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        db = Database(DB_PATH)
    except DbError as exc:
        QApplication.restoreOverrideCursor()
        QMessageBox.critical(None, APP_TITLE, str(exc))
        return 1
    if first_run:
        QApplication.restoreOverrideCursor()
    if db.created:
        QMessageBox.information(
            None, APP_TITLE,
            "Создана база данных с тестовыми данными:\n" + DB_PATH + "\n\n"
            "Учётные записи для входа:\n"
            "admin / Admin2026 — администратор\n"
            "manager1 / Manager2026 — менеджер\n"
            "trainer1 / Trainer2026 — тренер")

    login = LoginDialog(db)
    if login.exec_() != QDialog.Accepted:
        db.close()
        return 0

    window = MainWindow(db, login.user)
    add_theme_menu(window, app)
    window.show()
    code = app.exec_()
    db.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
