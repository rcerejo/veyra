"""Settings a person chooses because Veyra cannot know them."""
from contextlib import closing
import sqlite3

import pytest


@pytest.fixture
def lab(client, database):
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""DELETE FROM users; DELETE FROM events;
          CREATE TABLE experiments(experiment_id INTEGER, experiment_name TEXT); INSERT INTO experiments VALUES(1,'Button');
          CREATE TABLE experiment_assignments(experiment_id INTEGER, user_id INTEGER, variant TEXT, assigned_at TEXT);""")
        for i in range(1, 101):
            db.execute("INSERT INTO users(user_id,signup_date) VALUES(?,'2026-01-01')", (i,))
            db.execute("INSERT INTO experiment_assignments VALUES(1,?,?,'2026-01-01')", (i, 'A' if i <= 50 else 'B'))
            if i <= 15 or 50 < i <= 80:  # 15 of A and 30 of B
                db.execute("INSERT INTO events(event_id,user_id,event_type,event_timestamp) VALUES(?,?,'subscribe','2026-01-02')", (i, i))
        db.execute("INSERT INTO events(event_id,user_id,event_type,event_timestamp) VALUES(999,1,'visit','2026-03-01')")
        db.commit()
    return client


def test_the_control_group_is_chosen_not_guessed(lab):
    get = lambda **p: lab.get('/api/experiments', params={'conversion_event': 'subscribe', **p}).json()[0]
    asked = get()
    assert asked['status'] == 'not_analyzable' and asked['choose_control'] == ['A', 'B']
    chosen = get(control='A')
    assert chosen['groups'] == {'control': {'users': 50, 'conversions': 15}, 'treatment': {'users': 50, 'conversions': 30}}
    assert chosen['group_names'] == {'control': 'A', 'treatment': 'B'} and chosen['effect'] == pytest.approx(.3)
    assert get(control='B')['effect'] == pytest.approx(-.3)


def test_an_obvious_control_name_is_used_and_shown(lab, database):
    with closing(sqlite3.connect(database)) as db:
        db.execute("UPDATE experiment_assignments SET variant=CASE variant WHEN 'A' THEN 'Baseline' ELSE 'New button' END")
        db.commit()
    result = lab.get('/api/experiments', params={'conversion_event': 'subscribe'}).json()[0]
    assert result['group_names'] == {'control': 'Baseline', 'treatment': 'New button'} and result['effect'] == pytest.approx(.3)


def test_activation_uses_the_chosen_event(lab):
    assert lab.get('/api/metrics/retention').json()['activation']['rate'] is None
    body = lab.get('/api/metrics/retention', params={'activation_event': 'subscribe'}).json()
    assert body['activation'] == {'eligible_users': 100, 'activated_users': 45, 'rate': .45}
    assert body['activation_definition'].startswith('subscribe within seven')
