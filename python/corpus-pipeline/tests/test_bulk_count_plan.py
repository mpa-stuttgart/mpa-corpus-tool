from types import SimpleNamespace

from mpa_corpus import runtime, work


def test_bulk_plan_is_selected_only_for_configured_whole_scopes(monkeypatch):
    monkeypatch.setattr(runtime, 'config', lambda: SimpleNamespace(
        bulk_count_kinds=('vision.analyze',)))
    calls = []

    class Connection:
        def count_rows(self, sql, params):
            calls.append(('bulk', sql, params))
            return 12

        def execute(self, sql, params):
            calls.append(('regular', sql, params))
            return SimpleNamespace(fetchone=lambda: [3])

    conn = Connection()
    assert work._count_rows(conn, 'count', [1], {'kind': 'vision.analyze'}, None) == 12
    assert work._count_rows(conn, 'count', [1], {'kind': 'vision.analyze'}, 7) == 3
    assert work._count_rows(conn, 'count', [1], {'kind': 'store.item'}, None) == 3
    assert [c[0] for c in calls] == ['bulk', 'regular', 'regular']
    assert all(c[1:] == ('count', [1]) for c in calls)


def test_connections_without_bulk_plans_keep_the_regular_count(monkeypatch):
    monkeypatch.setattr(runtime, 'config', lambda: SimpleNamespace(
        bulk_count_kinds=('vision.analyze',)))
    conn = SimpleNamespace(execute=lambda sql, params:
                           SimpleNamespace(fetchone=lambda: [8]))
    assert work._count_rows(conn, 'count', (), {'kind': 'vision.analyze'}, None) == 8
