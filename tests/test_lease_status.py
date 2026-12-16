"""Leasing: the worker status of spec 4.3 is derived, never stored; working days for the reservation hold."""
from datetime import date

from docautomate import lease_status as S

TODAY = date(2026, 12, 9)          # a Wednesday
READY = {"Пристигане България", "Работещ"}
GONE = {"Отказ", "Уволнен", "Избягал"}


def derive(**kw):
    base = dict(today=TODAY, gender="M", stage="Работещ", docs_ready_stages=READY, inactive_stages=GONE)
    base.update(kw)
    return S.derive(**base)


def test_free_and_gendered_words():
    assert derive().key == "free" and derive().label == "Свободен"
    assert derive(gender="F").label == "Свободна"
    assert derive(gender="").label == "Свободен/а"
    assert derive().reservable and derive().free_from == TODAY


def test_inactive_by_flag_stage_or_expired_documents():
    assert derive(inactive=True).key == "inactive"
    assert derive(stage="Избягал").key == "inactive"
    assert derive(residence_until="2026-12-08").key == "inactive"
    assert derive(residence_until="2026-12-09").key == "free"         # the last valid day still counts
    assert not derive(inactive=True).reservable


def test_preparing_documents_is_a_preliminary_reservation_with_the_expected_arrival():
    st = derive(stage="Получена виза", arrival="2027-01-20")
    assert st.key == "preparing" and st.preliminary and st.reservable
    assert st.label == "Подготовка документи · пристига ~20.01.2027"
    assert derive(stage="Нов").label == "Подготовка документи"


def test_reserved_until_the_hold_day_then_free_again_without_a_timer():
    st = derive(pending_hold_until="2026-12-11", gender="F")
    assert st.key == "reserved" and st.label == "Резервирана до 11.12.2026" and not st.reservable
    assert derive(pending_hold_until="2026-12-09").key == "reserved"
    assert derive(pending_hold_until="2026-12-08").key == "free"      # the hold passed: free on read


def test_at_work_until_the_end_and_back_to_back_assignments():
    st = derive(assignments=[(date(2026, 9, 1), date(2027, 1, 15))])
    assert st.key == "working" and st.label == "На работа до 15.01.2027" and st.free_from == date(2027, 1, 16)
    chain = derive(assignments=[(date(2026, 9, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 3, 31))])
    assert chain.label == "На работа до 31.03.2027" and chain.free_from == date(2027, 4, 1)
    open_end = derive(assignments=[(date(2026, 9, 1), None)])
    assert open_end.key == "working" and not open_end.reservable and open_end.free_from is None
    # the assignment ends: free again, nothing stored
    assert derive(assignments=[(date(2026, 9, 1), date(2026, 12, 8))]).key == "free"
    # working beats a stale reservation and the documents stage
    assert derive(assignments=[(date(2026, 9, 1), date(2027, 1, 15))], stage="Нов").key == "working"


def test_planned_assignment_and_the_period_check():
    st = derive(assignments=[(date(2027, 2, 1), date(2027, 4, 30))], gender="F")
    assert st.key == "planned" and st.label == "Назначена от 01.02.2027 до 30.04.2027" and st.reservable
    assert S.period_conflict(st, date(2027, 1, 1), date(2027, 1, 31)) is None
    assert S.period_conflict(st, date(2027, 1, 15), date(2027, 2, 1)) == (date(2027, 2, 1), date(2027, 4, 30))


def test_working_days_skip_weekends_and_listed_holidays():
    assert S.add_working_days(date(2026, 12, 10), 2) == date(2026, 12, 14)      # Thu + 2 = Mon
    assert S.add_working_days(date(2026, 12, 12), 2) == date(2026, 12, 15)      # Sat + 2 = Tue
    assert S.add_working_days(date(2026, 12, 10), 2, {date(2026, 12, 11)}) == date(2026, 12, 15)
    assert S.add_working_days(date(2026, 12, 10), 0) == date(2026, 12, 10)


def test_end_of_a_period_in_weeks_or_months():
    assert S.end_of_period(date(2026, 12, 15), 6, "months") == date(2027, 6, 14)
    assert S.end_of_period(date(2027, 1, 31), 1, "months") == date(2027, 2, 28)
    assert S.end_of_period(date(2026, 11, 30), 3, "months") == date(2027, 2, 28)
    assert S.end_of_period(date(2026, 12, 7), 2, "weeks") == date(2026, 12, 20)
    assert S.end_of_period(date(2026, 12, 15), 12, "months") == date(2027, 12, 14)


def test_age():
    assert S.age("1994-03-12", TODAY) == 32
    assert S.age("1994-12-10", TODAY) == 31
    assert S.age(None, TODAY) is None
