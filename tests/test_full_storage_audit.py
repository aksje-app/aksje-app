"""Full snapshot and streaming evidence tests against real isolated PostgreSQL."""

from hashlib import sha256
import json

import pytest

from services import full_storage_audit as audit
from test_revision_trade_postgres import pg


def _seed(pg, kv=(), jsonl=()):
    with pg._conn() as conn, conn.cursor() as cur:
        if kv:
            cur.executemany('INSERT INTO app_kv_store(name,payload) VALUES (%s,%s)', kv)
        if jsonl:
            cur.executemany('INSERT INTO app_jsonl_store(id,name,payload) VALUES (%s,%s,%s)', jsonl)


def _rows(events):
    return [event for event in events if event['kind'] == 'row']


@pytest.mark.parametrize('key_collation', ['database_default', 'C', 'en_US'])
def test_full_audit_covers_every_name_and_jsonl_id_in_primary_key_order(pg, key_collation):
    if key_collation != 'database_default':
        from psycopg2 import sql
        with pg._conn() as conn, conn.cursor() as cur:
            collation = ('pg_catalog', 'C')
            if key_collation == 'en_US':
                cur.execute("SELECT n.nspname,c.collname FROM pg_collation c "
                            "JOIN pg_namespace n ON n.oid=c.collnamespace "
                            "WHERE c.collprovider='c' AND c.collencoding IN (-1,pg_char_to_encoding('UTF8')) "
                            "AND c.collcollate IN ('en_US.UTF-8','en_US.utf8','en_US.UTF8') "
                            "ORDER BY n.nspname,c.collname LIMIT 1")
                collation = cur.fetchone()
                if collation is None:
                    pytest.skip('This PostgreSQL host has no en_US UTF-8 libc collation')
            cur.execute(sql.SQL('ALTER TABLE app_kv_store ALTER COLUMN name TYPE text COLLATE {}').format(
                sql.Identifier(*collation)))
    raw = json.dumps({'private_evidence': 'must-never-appear-æøå-秘密'}, ensure_ascii=False)
    kv = [(f'learning_reporting/history/{i:03}.json', json.dumps({'i': i})) for i in range(139)]
    kv += [('', '{}'), ('Z.json', '{}'), ('Æ.json', raw), ('a.json', raw), ('🧪.json', '[]')]
    jsonl = [(1000 - i, f'events/{i % 5}.jsonl', json.dumps({'i': i})) for i in range(133)]
    _seed(pg, kv, jsonl)
    events = []
    result = audit.audit_all(pg, metadata_page_rows=7, max_document_bytes=128,
                             max_batch_bytes=200, emit=events.append)
    observed = _rows(events)
    assert result['status'] == 'AUDITED'
    assert result['rows'] == result['expected_rows'] == len(kv) + len(jsonl)
    assert result['unvisited_rows'] == 0
    assert result['hashed_rows'] == result['valid_json_rows'] == result['rows']
    assert result['transaction_read_only'] == 'on'
    assert result['transaction_isolation'] == 'repeatable read'
    # The name primary key follows its PostgreSQL collation, which need not
    # equal Python/UTF-8 byte order. One unpaged SQL read is an independent
    # ordering oracle for the small fixture; identity/hash checks below still
    # compare against every originally inserted row.
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT name FROM app_kv_store ORDER BY name')
        expected_names = [row[0] for row in cur.fetchall()]
    assert set(expected_names) == {name for name, _ in kv}
    if key_collation == 'C':
        assert expected_names == sorted(expected_names, key=lambda name: name.encode())
    elif key_collation == 'en_US':
        assert expected_names.index('Æ.json') < expected_names.index('Z.json')
    expected_ids = [('app_kv_store', name, None) for name in expected_names]
    expected_ids += [('app_jsonl_store', name, row_id) for row_id, name, _ in sorted(
        jsonl, key=lambda row: row[0])]
    assert [(row['table'], row['name'], row['id']) for row in observed] == expected_ids
    assert result['max_payload_batch_bytes_observed'] <= 200
    raw_by_identity = {('app_kv_store', name, None): value for name, value in kv}
    raw_by_identity.update({('app_jsonl_store', name, row_id): value for row_id, name, value in jsonl})
    for row in observed:
        expected = raw_by_identity[(row['table'], row['name'], row['id'])].encode('utf-8')
        assert row['wire_bytes'] == len(expected)
        assert row['wire_sha256'] == sha256(expected).hexdigest()
        assert row['native_value_bytes'] > 0
        assert row['json_valid'] is True
    assert result['wire_bytes'] == sum(len(value.encode()) for value in raw_by_identity.values())
    namespaces = [event for event in events if event['kind'] == 'namespace']
    assert sum(item['rows'] for item in namespaces) == result['rows']
    assert sum(item['wire_bytes'] for item in namespaces) == result['wire_bytes']
    assert sum(item['native_value_bytes'] for item in namespaces) == result['native_value_bytes']
    assert result['namespace_count'] == len(namespaces)
    assert audit.audit_all(pg, metadata_page_rows=19)['coverage_sha256'] == result['coverage_sha256']
    rendered = json.dumps({'result': result, 'events': events}, ensure_ascii=False)
    assert 'must-never-appear' not in rendered
    assert 'private_evidence' not in rendered


def test_duplicate_hashes_cover_cross_table_names_without_deletion_claim(pg):
    exact = '{"a":1,"b":"ø"}'
    semantic_only = '{ "b": "ø", "a": 1 }'
    _seed(pg, [('alpha/one.json', exact), ('beta/two.json', exact), ('beta/reordered.json', semantic_only)],
          [(9, 'logs/first.jsonl', exact), (2, 'logs/first.jsonl', exact),
           (15, 'logs/only-same-name.jsonl', '{}'), (16, 'logs/only-same-name.jsonl', '{}')])
    events = []
    result = audit.audit_all(pg, emit=events.append)
    groups = [event for event in events if event['kind'] == 'duplicate_group']
    assert result['duplicate_groups'] == 1
    assert result['duplicate_rows'] == 4
    assert result['duplicates_are_deletion_authority'] is False
    assert groups[0]['rows'] == 4 and groups[0]['distinct_names'] == 3
    assert groups[0]['wire_sha256'] == sha256(exact.encode()).hexdigest()
    assert groups[0]['safe_to_delete'] is False
    members = [event for event in events if event['kind'] == 'duplicate_member']
    assert len(members) == 4
    assert sorted(event['id'] for event in members if event['table'] == 'app_jsonl_store') == [2, 9]
    assert 'beta/reordered.json' not in {event['name'] for event in members}


def test_all_seven_aggregate_arrays_stream_above_regular_document_budget(pg, monkeypatch):
    assert len(audit.AGGREGATE_KEYS) == 7
    assert audit.AGGREGATE_KEYS == {repository(pg).key for repository in audit.REPOSITORIES}
    entries = [{'label': 'escaped , ] \\" å', 'row': i} for i in range(80)]
    raw = json.dumps(entries, ensure_ascii=False)
    _seed(pg, [(name, raw) for name in audit.AGGREGATE_KEYS])
    calls = []
    real_iterator = pg._iter_local_json_array
    def iterator(path, *, strict=False):
        calls.append(path.stat().st_size)
        yield from real_iterator(path, strict=strict)
    monkeypatch.setattr(pg, '_iter_local_json_array', iterator)
    real_loads = audit.json.loads
    def bounded_loads(value, **kwargs):
        assert len(value.encode()) <= 128, 'Whole aggregate passed to json.loads'
        return real_loads(value, **kwargs)
    monkeypatch.setattr(audit.json, 'loads', bounded_loads)
    events = []
    result = audit.audit_all(pg, max_document_bytes=128, max_batch_bytes=128, emit=events.append)
    assert result['status'] == 'AUDITED'
    assert result['rows'] == 7
    assert calls == [len(raw.encode())] * 7
    assert result['classifications'] == {'VALID_JSON_ARRAY': 7}
    assert result['max_payload_batch_bytes_observed'] == 0
    for row in _rows(events):
        assert row['aggregate_elements'] == 80
        assert row['wire_sha256'] == sha256(raw.encode()).hexdigest()


def test_invalid_and_oversized_rows_are_counted_and_incomplete_without_payloads(pg):
    aggregate = next(iter(audit.AGGREGATE_KEYS))
    bad = '{"secret":"unprintable-sensitive-payload"'
    oversized = json.dumps({'secret': 'x' * 300})
    _seed(pg, [('bad.json', bad), ('large.json', oversized), ('valid.json', '{}'),
               (aggregate, '[{"nested":[1,NaN]}]')],
          [(3, 'events.jsonl', 'Infinity'), (1, 'events.jsonl', '{}')])
    events = []
    result = audit.audit_all(pg, max_document_bytes=64, max_batch_bytes=64, emit=events.append)
    assert result['status'] == 'INCOMPLETE'
    assert result['rows'] == result['expected_rows'] == 6
    assert result['unvisited_rows'] == 0
    assert result['classifications'] == {'INVALID_JSON': 3, 'INCOMPLETE_OVERSIZED': 1, 'VALID_JSON': 2}
    assert result['hashed_rows'] == 5
    large = next(row for row in _rows(events) if row['name'] == 'large.json')
    assert large['wire_sha256'] is None and large['json_valid'] is None
    bad_row = next(row for row in _rows(events) if row['name'] == 'bad.json')
    assert bad_row['wire_sha256'] == sha256(bad.encode()).hexdigest()
    assert bad_row['json_valid'] is False
    assert 'unprintable-sensitive-payload' not in json.dumps(events)


@pytest.mark.parametrize('raw', ['[] trailing', '[1,]', '[1 2]', '{"a":1}', '[', '["unterminated]'])
def test_malformed_aggregate_never_reports_success(pg, raw):
    _seed(pg, [(next(iter(audit.AGGREGATE_KEYS)), raw)])
    result = audit.audit_all(pg)
    assert result['status'] == 'INCOMPLETE'
    assert result['classifications'] == {'INVALID_JSON': 1}


def test_aggregate_element_budget_prevents_whole_giant_element_parse(pg, monkeypatch):
    name = next(iter(audit.AGGREGATE_KEYS))
    raw = json.dumps([{'one': 'x' * 2000}])
    _seed(pg, [(name, raw)])
    def forbidden(*_args, **_kwargs):
        pytest.fail('Decoder should not be entered for an over-budget element')
    monkeypatch.setattr(pg, '_iter_local_json_array', forbidden)
    events = []
    result = audit.audit_all(pg, max_document_bytes=128, max_batch_bytes=128, emit=events.append)
    assert result['status'] == 'INCOMPLETE'
    assert result['classifications'] == {'INCOMPLETE_ARRAY_ELEMENT_BUDGET': 1}
    assert _rows(events)[0]['wire_sha256'] == sha256(raw.encode()).hexdigest()
    assert _rows(events)[0]['json_valid'] is None


def test_valid_large_exponent_and_quoted_constant_names_are_json(pg):
    _seed(pg, [(next(iter(audit.AGGREGATE_KEYS)), '[1e10000,{"a":"Infinity and NaN"}]')])
    assert audit.audit_all(pg)['status'] == 'AUDITED'


def test_repeatable_snapshot_survives_concurrent_updates_and_insertions(pg):
    original = [(f'collection/{i:03}.json', json.dumps({'version': 1, 'i': i})) for i in range(21)]
    _seed(pg, original, [(i, 'events.jsonl', '{}') for i in range(1, 6)])
    events, changed = [], False
    def emit(event):
        nonlocal changed
        events.append(event)
        if event['kind'] == 'row' and not changed:
            changed = True
            with pg._conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE app_kv_store SET payload='{}' WHERE name='collection/020.json'")
                cur.execute("INSERT INTO app_kv_store(name,payload) VALUES ('collection/new.json','{}')")
                cur.execute("INSERT INTO app_jsonl_store(id,name,payload) VALUES (100,'events.jsonl','{}')")
    result = audit.audit_all(pg, metadata_page_rows=2, emit=emit)
    assert result['status'] == 'AUDITED'
    assert result['rows'] == 26
    assert 'collection/new.json' not in {row['name'] for row in _rows(events)}
    last = next(row for row in _rows(events) if row['name'] == 'collection/020.json')
    assert last['wire_sha256'] == sha256(original[-1][1].encode()).hexdigest()
    assert audit.audit_all(pg)['rows'] == 28


def test_snapshot_budget_marks_unvisited_rows_incomplete(pg):
    _seed(pg, [('one.json', '{}')])
    result = audit.audit_all(pg, max_snapshot_seconds=0.000000001)
    assert result['status'] == 'INCOMPLETE'
    assert result['unvisited_rows'] == result['expected_rows'] == 1
    assert result['incomplete_reason'] == 'SNAPSHOT_TIME_BUDGET'


def test_output_failure_is_not_silently_reported_as_success(pg):
    _seed(pg, [('one.json', '{}')])
    def broken(_event):
        raise OSError('Evidence destination failed')
    with pytest.raises(OSError, match='Evidence destination failed'):
        audit.audit_all(pg, emit=broken)


def test_empty_tables_and_invalid_budgets(pg):
    result = audit.audit_all(pg)
    assert result['status'] == 'AUDITED' and result['rows'] == 0
    assert result['tables']['app_jsonl_store']['expected_rows'] == 0
    with pytest.raises(ValueError, match='budgets'):
        audit.audit_all(pg, max_document_bytes=200, max_batch_bytes=100)
    with pytest.raises(ValueError, match='timeout'):
        audit.audit_all(pg, statement_timeout_seconds=0)
    pg.allow_local_fallback = True
    with pytest.raises(ValueError, match='authoritative'):
        audit.audit_all(pg)


def _original_json_failure(pg, raw, *, jsonl=False):
    if jsonl:
        _seed(pg, [('other.json', '{}')], [(43, 'events/problem.jsonl', raw)])
    else:
        _seed(pg, [('other.json', '{}'), ('super_portfolio/state.json', raw)])
    events = []
    original = audit.audit_all(pg, emit=events.append)
    exceptions = [row for row in _rows(events) if row['status'] == 'INVALID_JSON']
    return original, exceptions


def test_compatibility_supplement_preserves_original_status_raw_bytes_and_exact_private_paths(pg):
    raw = '{"private":"must-not-leak","a/b":[NaN,{"~child":Infinity}],"neg":-Infinity}'
    original, exceptions = _original_json_failure(pg, raw)
    original_copy, exceptions_copy = json.loads(json.dumps(original)), json.loads(json.dumps(exceptions))
    events = []
    result = audit.audit_json_compatibility(pg, original, exceptions, emit=events.append)
    assert result['status'] == 'WHOLE_DATASET_AUDITED_WITH_PREEXISTING_NONSTANDARD_JSON'
    assert result['original_status'] == original['status'] == 'INCOMPLETE'
    assert original == original_copy and exceptions == exceptions_copy
    assert result['original_coverage_sha256'] == original['coverage_sha256']
    assert result['application_json_valid_rows'] == result['matched_raw_sha256_rows'] == 1
    assert result['json_standard_valid_rows'] == 0
    assert result['whole_dataset_application_json_valid_rows'] == original['rows'] == 2
    assert result['constant_tokens'] == result['constant_nodes'] == {'NaN': 1, 'Infinity': 1, '-Infinity': 1}
    assert result['automatic_repack_approval'] is False
    assert result['transaction_read_only'] == 'on'
    assert result['transaction_isolation'] == 'repeatable read'
    nodes = [event for event in events if event['kind'] == 'nonstandard_json_node']
    assert [node['json_pointer'] for node in nodes] == ['/a~1b/0', '/a~1b/1/~0child', '/neg']
    assert [node['object_member_ordinals'] for node in nodes] == [[1], [1, 0], [2]]
    assert 'must-not-leak' not in json.dumps({'result': result, 'events': events})
    assert result['exception_sources'][0]['wire_sha256'] == sha256(raw.encode()).hexdigest()
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT payload FROM app_kv_store WHERE name='super_portfolio/state.json'")
        assert cur.fetchone()[0] == raw
    assert audit.audit_all(pg)['coverage_sha256'] == original['coverage_sha256']


def test_compatibility_counts_all_duplicate_raw_members_but_not_quoted_words(pg):
    original, exceptions = _original_json_failure(pg, '{"same":NaN,"same":Infinity,"words":["NaN","Infinity"]}')
    events = []
    result = audit.audit_json_compatibility(pg, original, exceptions, emit=events.append)
    assert result['constant_nodes'] == {'NaN': 1, 'Infinity': 1}
    nodes = [event for event in events if event['kind'] == 'nonstandard_json_node']
    assert [event['json_pointer'] for event in nodes] == ['/same', '/same']
    assert [event['object_member_ordinals'] for event in nodes] == [[0], [1]]


def test_compatibility_matches_jsonl_name_and_exact_id(pg):
    original, exceptions = _original_json_failure(pg, '{"a":NaN}', jsonl=True)
    result = audit.audit_json_compatibility(pg, original, exceptions)
    assert result['status'] == 'WHOLE_DATASET_AUDITED_WITH_PREEXISTING_NONSTANDARD_JSON'
    assert result['exception_sources'][0]['id'] == 43
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE app_jsonl_store SET name='different.jsonl' WHERE id=43")
    result = audit.audit_json_compatibility(pg, original, exceptions)
    assert result['status'] == 'INCOMPLETE'
    assert result['exception_classifications'] == {'MISSING_ORIGINAL_EXCEPTION': 1}


@pytest.mark.parametrize('raw', ['{"a":NaN} trailing', '{"a":NaN,}', '{"a":', '[NaN,,Infinity]'])
def test_nonstandard_tokens_do_not_explain_unparseable_json(pg, raw):
    original, exceptions = _original_json_failure(pg, raw)
    result = audit.audit_json_compatibility(pg, original, exceptions)
    assert result['status'] == 'INCOMPLETE'
    assert result['exception_classifications'] == {'UNPARSEABLE_APPLICATION_JSON': 1}
    assert result['application_json_valid_rows'] == 0
    assert result['whole_dataset_application_json_valid_rows'] is None


@pytest.mark.parametrize('change,expected', [('update', 'RAW_SOURCE_CHANGED'), ('delete', 'MISSING_ORIGINAL_EXCEPTION')])
def test_compatibility_rejects_changed_or_missing_original_row(pg, change, expected):
    original, exceptions = _original_json_failure(pg, '{"a":NaN}')
    with pg._conn() as conn, conn.cursor() as cur:
        if change == 'update':
            cur.execute("UPDATE app_kv_store SET payload='{\"a\":Infinity}' WHERE name='super_portfolio/state.json'")
        else:
            cur.execute("DELETE FROM app_kv_store WHERE name='super_portfolio/state.json'")
    result = audit.audit_json_compatibility(pg, original, exceptions)
    assert result['status'] == 'INCOMPLETE'
    assert result['exception_classifications'] == {expected: 1}


def test_compatibility_requires_complete_unique_original_exception_set_and_hash_coverage(pg):
    original, exceptions = _original_json_failure(pg, '{"a":NaN}')
    with pytest.raises(ValueError, match='exactly once'):
        audit.audit_json_compatibility(pg, original, [])
    with pytest.raises(ValueError, match='Duplicate'):
        audit.audit_json_compatibility(pg, original, exceptions + exceptions)
    changes = [
        {'hashed_rows': 1}, {'unvisited_rows': 1}, {'status': 'AUDITED'},
        {'classifications': {'VALID_JSON': 1, 'INCOMPLETE_OVERSIZED': 1}},
        {'coverage_sha256': 'wrong'}, {'database': 'wrong_database'},
    ]
    for change in changes:
        with pytest.raises(ValueError):
            audit.audit_json_compatibility(pg, {**original, **change}, exceptions)


def test_compatibility_budget_or_unreproduced_failure_cannot_certify(pg):
    original, exceptions = _original_json_failure(pg, '{"a":NaN,"big":"' + 'x' * 2000 + '"}')
    result = audit.audit_json_compatibility(pg, original, exceptions, max_document_bytes=128)
    assert result['status'] == 'INCOMPLETE'
    assert result['exception_classifications'] == {'INCOMPLETE_OVERSIZED': 1}
    timed = audit.audit_json_compatibility(pg, original, exceptions, max_snapshot_seconds=0.000000001)
    assert timed['status'] == 'INCOMPLETE' and timed['unvisited_exception_rows'] == 1


def test_compatibility_output_failure_does_not_return_certificate(pg):
    original, exceptions = _original_json_failure(pg, '{"a":NaN}')
    def broken(_event):
        raise OSError('Private evidence output failed')
    with pytest.raises(OSError, match='Private evidence output failed'):
        audit.audit_json_compatibility(pg, original, exceptions, emit=broken)
