"""What must not happen: a dead worker, a silent approval, a lost decision, a request from another site."""

import csv
import io
import json
import sqlite3
import time
import zipfile

import pytest
from alembic import command
from test_api import FakeProvider, client, receipt_pdf, run_queue, upload

from citefield.api import create_app
from citefield.providers import ReadResult
from citefield.service import MAX_ATTEMPTS, Service, Worker, clean_name
from citefield.store import _config, engine_for


class Answers(FakeProvider):
    """Fixed answers for read 1 (sees the word list) and read 2 (image only)."""

    def __init__(self, first, second="{}"):
        self.first, self.second = first, second

    def read(self, prompt, images, json_schema=None):
        return ReadResult(self.first if "OCR words" in prompt else self.second, self.model)


def fields_json(*rows):
    return json.dumps({"fields": [dict(zip(("field", "value", "word_ids", "item"), r, strict=False)) for r in rows]})


def read_one(tmp_path, provider):
    c, service = client(tmp_path, provider)
    doc_id = upload(c).json()["id"]
    run_queue(service)
    return c, service, c.get(f"/api/documents/{doc_id}").json()


# --- nothing is approved silently


def test_values_read_1_skipped_are_put_up_for_review(tmp_path):
    first = fields_json(("merchant", "COFFEE HOUSE", [0, 1]))
    c, _, doc = read_one(tmp_path, Answers(first, fields_json(("merchant", "COFFEE HOUSE"), ("total", "7.50"))))
    total = next(f for f in doc["field_list"] if f["name"] == "total")
    assert total["status"] == "review" and total["citation"] == "missing" and total["box"] is None
    assert total["triggers"] == ["second_read"] and doc["to_review"] == 1
    assert "only the second read" in total["reasons"][0]
    assert c.get("/api/stats").json()["triggers"] == {"second_read": 1}


@pytest.mark.parametrize("second", ["", "sorry", "{}", '{"fields": []}'])
def test_an_empty_or_unreadable_second_read_approves_nothing(tmp_path, second):
    _, _, doc = read_one(tmp_path, Answers(fields_json(("merchant", "COFFEE HOUSE", [0, 1])), second))
    assert doc["status"] == "ready" and doc["counts"]["auto"] == 0 and doc["to_review"] == 1


@pytest.mark.parametrize("first", ['{"fields": []}', '{"fields": [{"field": "nope", "value": "1"}]}'])
def test_a_document_without_any_value_fails_instead_of_looking_checked(tmp_path, first):
    _, _, doc = read_one(tmp_path, Answers(first))
    assert doc["status"] == "failed" and "Neither read found" in doc["error"]


def test_one_read_timing_out_fails_the_document(tmp_path):
    class SecondTimesOut(FakeProvider):
        def read(self, prompt, images, json_schema=None):
            if "OCR words" not in prompt:
                raise TimeoutError("timed out")
            return super().read(prompt, images)

    _, _, doc = read_one(tmp_path, SecondTimesOut())
    assert doc["status"] == "failed" and "timed out" in doc["error"] and doc["field_list"] == []


def test_the_document_names_the_model_that_answered(tmp_path):
    class Alias(FakeProvider):
        def read(self, prompt, images, json_schema=None):
            return ReadResult(super().read(prompt, images).text, "model-5-6")

    assert read_one(tmp_path, Alias())[2]["model"] == "model-5-6"


# --- the worker survives


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.02)
    raise AssertionError("timed out waiting")


def test_garbled_answers_do_not_kill_the_worker(tmp_path):
    garbled = '{"fields":[{"field":"item.total","value":"7.50\\ud800","item":1e30,"word_ids":[1],"confidence":NaN}]}'
    c, service = client(tmp_path, Answers(garbled, garbled))
    worker = Worker(service, 0.01)
    worker.start()
    try:
        doc_id = upload(c).json()["id"]
        wait_for(lambda: c.get(f"/api/documents/{doc_id}").json()["status"] in ("ready", "failed"))
        assert worker.is_alive()
    finally:
        worker.stop()
        worker.join(5)


def test_the_worker_goes_on_after_a_database_error(tmp_path, monkeypatch):
    c, service = client(tmp_path, FakeProvider())
    real, calls = service.process, []

    def flaky(doc_id):
        calls.append(doc_id)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        real(doc_id)

    monkeypatch.setattr(service, "process", flaky)
    worker = Worker(service, 0.01)
    worker.start()
    try:
        doc_id = upload(c).json()["id"]
        wait_for(lambda: c.get(f"/api/documents/{doc_id}").json()["status"] == "ready")
        assert calls == [doc_id, doc_id]  # taken up again, not left in "processing"
    finally:
        worker.stop()
        worker.join(5)


def test_a_document_that_takes_the_program_down_is_set_aside(tmp_path):
    c, service = client(tmp_path, FakeProvider())
    doc_id = upload(c).json()["id"]
    for _ in range(MAX_ATTEMPTS):
        assert service.claim_next() == doc_id  # ... and the process dies here
        service.recover()
    doc = c.get(f"/api/documents/{doc_id}").json()
    assert service.claim_next() is None and doc["status"] == "failed" and "interrupted" in doc["error"]
    assert c.post(f"/api/documents/{doc_id}/retry").status_code == 202
    run_queue(service)
    assert c.get(f"/api/documents/{doc_id}").json()["status"] == "ready"


@pytest.mark.parametrize("late", ["finishes", "fails"])
def test_a_second_server_on_the_same_folder_does_not_undo_a_review(tmp_path, late):
    class Slow(FakeProvider):
        def read(self, prompt, images, json_schema=None):
            if "OCR words" in prompt and not self.seen:
                self.seen.append(1)
                other = Service(tmp_path, FakeProvider)  # starts meanwhile and takes the document up again
                other.recover()
                run_queue(other)
                doc = c.get(f"/api/documents/{doc_id}").json()
                fid = doc["field_list"][0]["id"]
                assert c.patch(f"/api/documents/{doc_id}/fields/{fid}", json={"value": "by hand"}).is_success
            if late == "fails":
                raise TimeoutError("timed out")
            return super().read(prompt, images)

    provider = Slow()
    provider.seen = []
    c, service = client(tmp_path, provider)
    doc_id = upload(c).json()["id"]
    service.process(service.claim_next())
    doc = c.get(f"/api/documents/{doc_id}").json()
    assert doc["status"] == "ready" and doc["field_list"][0]["value"] == "by hand"


def test_logs_do_not_hold_what_the_document_says(tmp_path, caplog):
    c, service = client(tmp_path, Answers("SECRET-4711 is the total", "{}"))
    upload(c)
    run_queue(service)
    engine = engine_for(tmp_path)
    with pytest.raises(Exception, match="no such table") as e, engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO nowhere VALUES (?)", ("SECRET-4711",))
    engine.dispose()
    assert "failed" in caplog.text and "SECRET-4711" not in caplog.text + str(e.value)


def test_an_existing_database_is_migrated_with_its_rows(tmp_path):
    engine = engine_for(tmp_path)
    cfg = _config(engine)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0001")
    with engine.begin() as conn:
        now = "2026-12-01 10:00:00"
        conn.exec_driver_sql(
            "INSERT INTO documents VALUES"
            " ('d','a.pdf','s','receipt','ready',NULL,'x','m','[]','[]','[]','[]','{}',?,?)",
            (now, now),
        )
        conn.exec_driver_sql(
            "INSERT INTO fields VALUES (1,'d',0,'total','7.50',NULL,0.9,'[]','exact',NULL,0,'auto','[]','7.50',NULL)"
        )
    engine.dispose()
    c, _ = client(tmp_path, FakeProvider())
    (field,) = c.get("/api/documents/d").json()["field_list"]
    assert field["value"] == "7.50" and field["version"] == 0
    assert c.patch("/api/documents/d/fields/1", json={"approve": True}).json()["version"] == 1


# --- two reviewers


def total_of(c, doc_id):
    return next(f for f in c.get(f"/api/documents/{doc_id}").json()["field_list"] if f["name"] == "total")


def test_an_approval_never_confirms_a_value_someone_else_changed(tmp_path):
    c, _, doc = read_one(tmp_path, FakeProvider())
    url = f"/api/documents/{doc['id']}/fields/{total_of(c, doc['id'])['id']}"
    first = c.patch(url, json={"value": "9.99", "version": 0}).json()
    assert first["status"] == "corrected" and first["version"] == 1
    r = c.patch(url, json={"approve": True, "version": 0})  # a second tab still shows 7.50
    assert r.status_code == 409 and "someone else" in r.json()["detail"]
    assert total_of(c, doc["id"])["value"] == "9.99"
    assert c.patch(url, json={"approve": True}).status_code == 200  # scripts may leave the version out


def test_a_correction_refreshes_what_was_said_about_the_value(tmp_path):
    c, _, doc = read_one(tmp_path, FakeProvider())
    total = total_of(c, doc["id"])
    url = f"/api/documents/{doc['id']}/fields/{total['id']}"
    r = c.patch(url, json={"value": "  9.99 "}).json()
    assert r["value"] == "9.99" and r["citation"] == "outside" and r["box"] == total["box"]
    rules = c.get(f"/api/documents/{doc['id']}").json()["rules"]
    assert rules[0]["outcome"] == "skipped" and "inconclusive" in rules[0]["detail"]  # 4.50 + 3.00 is not 9.99
    r = c.patch(url, json={"value": "7.50"}).json()  # back to what was read
    assert r["status"] == "approved" and r["citation"] == "exact"
    assert c.get(f"/api/documents/{doc['id']}").json()["rules"] == doc["rules"]
    r = c.patch(url, json={"value": ""}).json()  # "this is not on the document"
    assert r["value"] == "" and r["status"] == "corrected"
    assert c.patch(url, json={"value": "x" * 10_001}).status_code == 422


def test_an_empty_decision_changes_nothing(tmp_path):
    c, _, doc = read_one(tmp_path, FakeProvider())
    total = total_of(c, doc["id"])
    assert c.patch(f"/api/documents/{doc['id']}/fields/{total['id']}", json={}).json() == total


# --- files


def test_deleting_a_document_removes_its_pages_unless_another_one_needs_them(tmp_path):
    c, service = client(tmp_path, FakeProvider())
    pdf = receipt_pdf()
    a = upload(c, pdf).json()
    b = upload(c, pdf, name="again.pdf").json()
    assert a["duplicate_of"] is None and b["duplicate_of"] == a["id"]
    run_queue(service)
    assert len(list((tmp_path / "ingest").iterdir())) == 1
    c.delete(f"/api/documents/{a['id']}")
    assert c.get(f"/api/documents/{b['id']}/pages/1.png").status_code == 200
    c.delete(f"/api/documents/{b['id']}")
    assert list((tmp_path / "ingest").iterdir()) == [] and list((tmp_path / "uploads").iterdir()) == []


def test_deleting_while_it_is_being_read_leaves_nothing_behind(tmp_path):
    c, service = client(tmp_path, None)

    class DeletesItself(FakeProvider):
        def read(self, prompt, images, json_schema=None):
            if "OCR words" in prompt:
                service.delete(doc_id)
            return super().read(prompt, images)

    service.provider = DeletesItself
    doc_id = upload(c).json()["id"]
    run_queue(service)
    assert c.get("/api/documents").json() == [] and list((tmp_path / "ingest").iterdir()) == []


@pytest.mark.parametrize(
    "sent,kept",
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\fatura.pdf", "fatura.pdf"),
        ("a\r\nSet-Cookie: x.pdf", "aSet-Cookie: x.pdf"),
        ("fdp.\u202eexe.pdf", "fdp.exe.pdf"),
        ("..", ".."),
        ("", "document"),
        ("x" * 400, "x" * 255),
    ],
)
def test_file_names_are_labels_not_paths(sent, kept):
    assert clean_name(sent) == kept


def test_a_file_name_cannot_leave_the_data_folder(tmp_path):
    c, service = client(tmp_path / "data", FakeProvider())
    upload(c, name="../../../escaped.pdf")
    run_queue(service)
    assert not list(tmp_path.rglob("escaped*")) and [p.name for p in tmp_path.iterdir()] == ["data"]


@pytest.mark.parametrize("name", ["fatura-şubat.pdf", 'a"b;c%.pdf', "請求書.pdf"])
def test_export_with_any_file_name(tmp_path, name):
    c, service = client(tmp_path, FakeProvider())
    doc_id = upload(c, name=name).json()["id"]
    run_queue(service)
    r = c.get(f"/api/documents/{doc_id}/export?format=csv")
    assert r.status_code == 200
    header = r.headers["content-disposition"]
    assert header.isascii() and "filename*=UTF-8''" in header and header.count('"') == 2


def sheet(blob, n):
    return zipfile.ZipFile(io.BytesIO(blob)).read(f"xl/worksheets/sheet{n}.xml").decode()


def test_formulas_from_a_document_stay_text_in_every_export(tmp_path):
    c, _, doc = read_one(tmp_path, FakeProvider())
    url = f"/api/documents/{doc['id']}/fields/{doc['field_list'][0]['id']}"
    for evil in ("=1+1", "{=1+1}", '=HYPERLINK("http://x","y")', "@SUM(1)", "+cmd|' /C calc'!A0", "-2+3", "＝1+1"):
        assert c.patch(url, json={"value": evil}).status_code == 200
        rows = list(csv.reader(io.StringIO(c.get(f"/api/documents/{doc['id']}/export?format=csv").text)))
        assert rows[1][1][0] in "'{", evil
        for path in (f"/api/documents/{doc['id']}/export?format=xlsx", f"/api/export?ids={doc['id']}"):
            assert "<f>" not in sheet(c.get(path).content, 1)


def test_csv_keeps_signed_money_as_it_is_printed():
    from citefield.export import _safe

    for v in ("-$3.00", "-3.00", "- 3.00", "-3.00 €", "+1,250", "-5%"):
        assert _safe(v) == v
    for v in ("-A1", "-3+2", "+1;cmd", "-$A$1"):
        assert _safe(v) == "'" + v


def test_items_sheet_for_several_documents_and_repeated_values(tmp_path):
    c, service = client(tmp_path, FakeProvider())
    ids = [upload(c, name=n).json()["id"] for n in ("a.pdf", "b.pdf")]
    run_queue(service)
    blob = c.get("/api/export", params={"ids": ",".join(ids)}).content
    assert sheet(blob, 2).count("<row ") == 5  # a header and two items of each document

    twice = fields_json(("item.total", "4.50", [3], 1), ("item.total", "3.00", [5], 1))
    (tmp_path / "x").mkdir()
    c, _, doc = read_one(tmp_path / "x", Answers(twice, twice))
    assert sheet(c.get(f"/api/documents/{doc['id']}/export?format=xlsx").content, 2).count("<row ") == 3
    assert doc["counts"]["auto"] == 0  # two values for one field of one item


# --- requests


@pytest.mark.parametrize(
    "host,ok",
    [
        ("127.0.0.1:8484", True),
        ("localhost", True),
        ("[::1]:8484", True),
        ("192.168.1.20:8484", True),
        ("nas:8484", True),
        ("app.localhost", True),
        ("docs.example.com", True),  # listed below
        ("evil.example", False),
        ("evil.example:8484", False),
        ("127.0.0.1.evil.example", False),
    ],
)
def test_only_known_host_names_are_answered(tmp_path, monkeypatch, host, ok):
    monkeypatch.setenv("CITEFIELD_ALLOWED_HOSTS", "docs.example.com, other.example")
    c, _ = client(tmp_path, FakeProvider())
    assert (c.get("/api/documents", headers={"host": host}).status_code == 200) is ok


@pytest.mark.parametrize(
    "headers,ok",
    [
        ({}, True),  # curl and scripts
        ({"origin": "http://testserver"}, True),
        ({"sec-fetch-site": "same-origin", "origin": "http://localhost:5173"}, True),  # the Vite dev proxy
        ({"origin": "https://evil.example"}, False),
        ({"origin": "null"}, False),
        ({"sec-fetch-site": "cross-site"}, False),
        ({"sec-fetch-site": "same-site"}, False),  # another port of this machine
    ],
)
def test_other_sites_cannot_write(tmp_path, headers, ok):
    c, _ = client(tmp_path, FakeProvider())
    r = c.post("/api/documents", files={"file": ("r.pdf", receipt_pdf())}, data={"schema": "receipt"}, headers=headers)
    assert r.status_code == (202 if ok else 403)
    assert len(c.get("/api/documents").json()) == int(ok)
    assert "access-control-allow-origin" not in r.headers


def test_an_upload_without_a_length_is_refused(tmp_path):
    c, _ = client(tmp_path, FakeProvider())
    r = c.post("/api/documents", content=iter([b"x"]), headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code == 411


def test_unknown_endpoints_answer_as_an_api(tmp_path):
    c, _ = client(tmp_path, FakeProvider())
    r = c.get("/api/documentz")
    assert r.status_code == 404 and "no such endpoint" in r.json()["detail"]
    assert c.get("/api/health").headers["x-content-type-options"] == "nosniff"


def test_settings_hide_credentials_in_the_address_and_say_what_is_wrong(tmp_path, monkeypatch):
    monkeypatch.setenv("CITEFIELD_PROVIDER", "openai")
    monkeypatch.setenv("CITEFIELD_BASE_URL", "https://" + "user:hunter2" + "@llm.example/v1?key=s3cret")
    app = create_app(tmp_path, worker=False)
    from fastapi.testclient import TestClient

    r = TestClient(app).get("/api/settings")
    assert r.json()["base_url"] == "https://llm.example/v1" and "no default model" in r.json()["provider_error"]
    assert "hunter2" not in r.text and "s3cret" not in r.text


def test_days_begin_where_the_user_is(tmp_path):
    c, _ = client(tmp_path, FakeProvider())
    upload(c)
    for offset in (-720, 0, 180, 840):
        st = c.get("/api/stats", params={"days": 2, "utc_offset": offset}).json()
        assert [d["documents"] for d in st["per_day"]] == [0, 1]


# --- schemas


def test_a_broken_schema_file_does_not_hide_the_others(tmp_path):
    c, _ = client(tmp_path, FakeProvider())
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "broken.json").write_text("{", "utf-8")
    (tmp_path / "schemas" / "bad name.json").write_text("{}", "utf-8")
    got = {s["name"]: s for s in c.get("/api/schemas").json()}
    assert set(got) == {"invoice", "receipt", "broken", "bad name"}
    assert "error" in got["broken"] and "error" not in got["invoice"]


GOOD = {"fields": [{"name": "total", "kind": "amount"}]}


def test_creating_a_schema_does_not_replace_one(tmp_path):
    c, _ = client(tmp_path, FakeProvider())
    assert c.put("/api/schemas/mine?create=true", json=GOOD).status_code == 200
    assert c.put("/api/schemas/mine?create=true", json=GOOD).status_code == 409
    assert c.put("/api/schemas/mine", json=GOOD).status_code == 200
    for reserved in ("new", "con", "NUL", "com1"):
        assert c.put(f"/api/schemas/{reserved}", json=GOOD).status_code == 422
    assert c.put("/api/schemas/Invoice", json=GOOD).status_code == 409


def test_a_deleted_schema_is_named_in_the_error(tmp_path):
    c, service = client(tmp_path, FakeProvider())
    c.put("/api/schemas/mine", json=GOOD)
    doc_id = upload(c, schema="mine").json()["id"]
    c.delete("/api/schemas/mine")
    run_queue(service)
    assert "'mine' no longer exists" in c.get(f"/api/documents/{doc_id}").json()["error"]


AMOUNTS = [{"name": "a", "kind": "amount"}, {"name": "b", "kind": "amount"}, {"name": "t", "kind": "text"}]


@pytest.mark.parametrize(
    "body",
    [
        {"fields": [{"name": ""}]},
        {"fields": [{"name": " a"}]},
        {"fields": ["a"]},
        {"fields": [{"kind": "text"}]},
        {"fields": [{"name": "a", "description": 5}]},
        {"fields": AMOUNTS, "rules": [{"type": "add", "terms": [], "equals": "a"}]},
        {"fields": AMOUNTS, "rules": [{"type": "add", "terms": "a", "equals": "b"}]},
        {"fields": AMOUNTS, "rules": [{"type": "sum", "equals": "a"}]},
        {"fields": AMOUNTS, "rules": [{"type": "add", "terms": ["t"], "equals": "a"}]},
        {"fields": AMOUNTS, "rules": [{"type": "product", "factors": ["a"], "equals": "b"}]},
        {"fields": AMOUNTS, "rules": [{"type": "add", "terms": ["a"]}]},
        {"fields": AMOUNTS, "rules": ["x"]},
    ],
)
def test_schemas_that_could_never_work_are_refused(tmp_path, body):
    c, _ = client(tmp_path, FakeProvider())
    assert c.put("/api/schemas/mine", json=body).status_code == 422
