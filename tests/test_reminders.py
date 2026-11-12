from datetime import date
from decimal import Decimal

from po_reminder.ledger import Ledger
from po_reminder.models import Payment
from po_reminder.reminders import Notifier, collect_due, format_message, run_reminders, trigger_date

LEADS = [7, 3, 1, 0]


def make(tmp_path, pay=date(2026, 12, 7), po_id="A"):
    led = Ledger(tmp_path / "r.db")
    led.save(Payment(po_id, "meroke", Decimal(1_000_000), date(2026, 11, 6), date(2026, 12, 6), pay))
    return led


class Rec(Notifier):
    name = "rec"
    def __init__(self, fail=False): self.sent, self.fail = [], fail
    def send(self, s, b):
        if self.fail:
            raise RuntimeError("boom")
        self.sent.append((s, b))


def test_trigger_dates_move_off_weekend():
    pay = date(2026, 12, 7)                                  # Senin
    assert trigger_date(pay, 7) == date(2026, 11, 30)        # Senin
    assert trigger_date(pay, 3) == date(2026, 12, 4)         # Jumat (4 Des); 3 hari sblm = Jumat
    assert trigger_date(pay, 1) == date(2026, 12, 4)         # Minggu -> Jumat
    assert trigger_date(pay, 0) == date(2026, 12, 7)


def test_nothing_before_first_lead(tmp_path):
    assert collect_due(make(tmp_path), date(2026, 11, 29), LEADS) == []


def test_each_lead_fires_once_and_catches_up(tmp_path):
    led, n = make(tmp_path), Rec()
    out = run_reminders(led, [n], date(2026, 11, 30), LEADS)
    assert [r.kind for r in out] == ["T-7"]
    assert run_reminders(led, [n], date(2026, 11, 30), LEADS) == []      # idempoten
    assert run_reminders(led, [n], date(2026, 12, 3), LEADS) == []       # belum waktunya T-3
    out = run_reminders(led, [n], date(2026, 12, 4), LEADS)              # Jumat: T-3 dan T-1 jatuh bersamaan
    assert [r.kind for r in out] == ["T-3"]                              # pengingat 3 hari tetap terkirim
    assert out[0].days_left == 3 and out[0].superseded == ("T-1",)
    assert "T-1" in led.sent_kinds("A")                                  # T-1 ditandai terlewati
    assert [r.kind for r in run_reminders(led, [n], date(2026, 12, 7), LEADS)] == ["T-0"]
    assert len(n.sent) == 3


def test_job_down_for_days_sends_only_most_urgent(tmp_path):
    led = make(tmp_path)
    out = collect_due(led, date(2026, 12, 7), LEADS)
    assert [(r.kind, r.superseded) for r in out] == [("T-0", ("T-7", "T-3", "T-1"))]


def test_overdue_daily_until_paid(tmp_path):
    led, n = make(tmp_path), Rec()
    run_reminders(led, [n], date(2026, 12, 7), LEADS)
    o1 = run_reminders(led, [n], date(2026, 12, 8), LEADS)
    assert o1[0].kind.startswith("OVERDUE") and o1[0].days_left == -1
    assert run_reminders(led, [n], date(2026, 12, 8), LEADS) == []
    assert run_reminders(led, [n], date(2026, 12, 9), LEADS)             # hari berikutnya ulang lagi
    led.mark_paid("A")
    assert run_reminders(led, [n], date(2026, 12, 10), LEADS) == []      # lunas -> berhenti


def test_dry_run_sends_and_records_nothing(tmp_path):
    led, n = make(tmp_path), Rec()
    run_reminders(led, [n], date(2026, 12, 7), LEADS, send=False)
    assert n.sent == [] and led.sent_kinds("A") == set()


def test_failed_channel_not_recorded_so_it_retries(tmp_path):
    led = make(tmp_path)
    assert run_reminders(led, [Rec(fail=True)], date(2026, 12, 7), LEADS) == []
    assert led.sent_kinds("A") == set()
    assert run_reminders(led, [Rec()], date(2026, 12, 7), LEADS)         # run berikutnya berhasil


def test_one_channel_failure_does_not_block_other(tmp_path):
    led, good = make(tmp_path), Rec()
    run_reminders(led, [Rec(fail=True), good], date(2026, 12, 7), LEADS)
    assert len(good.sent) == 1 and "T-0" in led.sent_kinds("A")


def test_message_text(tmp_path):
    led = make(tmp_path)
    subj, body = format_message(collect_due(led, date(2026, 12, 8), LEADS), date(2026, 12, 8))
    assert "TERLAMBAT" in subj and "Rp 1,000,000" in body and "Senin 2026-12-07" in body


def test_all_channels_failed_exposes_failed_channels(tmp_path):
    led = make(tmp_path)
    run = run_reminders(led, [Rec(fail=True)], date(2026, 12, 7), LEADS)
    assert run == [] and run.failed_channels == ("rec",) and run.sent_channels == ()


def test_partial_failure_exposes_both_channels(tmp_path):
    led = make(tmp_path)
    run = run_reminders(led, [Rec(fail=True), Rec()], date(2026, 12, 7), LEADS)
    assert run.sent_channels == ("rec",) and run.failed_channels == ("rec",)


def test_no_notifiers_is_reported_as_failure(tmp_path):
    led = make(tmp_path)
    run = run_reminders(led, [], date(2026, 12, 7), LEADS)
    assert run.failed_channels == ("(tidak ada kanal)",)
