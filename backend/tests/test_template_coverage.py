"""Templates must answer the whole question or decline it, never drop a condition."""
import sqlite3
from contextlib import closing

import pytest

from app.query_engine.planner import deterministic_sql


@pytest.fixture
def ask(client, database):
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""
            CREATE TABLE orders (order_id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(user_id), order_timestamp TEXT, revenue REAL);
            INSERT INTO users VALUES (3, '2026-03-05', 'organic', 'US', 'mobile');
            INSERT INTO orders VALUES (1, 1, '2026-02-10T00:00:00', 100), (2, 2, '2026-03-10T00:00:00', 20), (3, 3, '2026-03-11T00:00:00', 5);
        """)
        db.commit()

    def run(question):
        response = client.post("/api/query", json={"question": question})
        assert response.status_code == 200, response.text
        return response.json()
    return run


@pytest.mark.parametrize("question,expected", [
    ("What was the total revenue in March 2026?", [[25]]),
    ("How much revenue did we make in March 2026?", [[25]]),
    ("What is the total revenue?", [[125]]),
    ("Total revenue on March 10 2026", [[20]]),
    ("Total revenue March 10 2026", [[20]]),
    ("Total revenue on or after March 10 2026", [[25]]),
    ("Show revenue by country in March 2026", [["CA", 20], ["US", 5]]),
    ("Show revenue by country", [["CA", 20], ["US", 105]]),
    ("How many orders were there in March 2026?", [[2]]),
    ("How many users signed up in March 2026?", [[1]]),
    ("What is total revenue from mobile users?", [[105]]),
    ("Show total revenue by country for mobile users", [["US", 105]]),
    ("Count users by country for mobile devices", [["US", 2]]),
    ("Show users by country for mobile devices", [["US", 2]]),
    ("Show total revenue by country excluding US", [["CA", 20]]),
    ("Total revenue from us users", [[105]]),
    ("How many users do we have?", [[3]]),
    ("Show daily active users in January 2026", [["2026-01-03", 2], ["2026-01-04", 1]]),
    ("Show daily active users in March 2026", []),
    ("Show the 2 most recent orders", [[3, 3, "2026-03-11T00:00:00", 5], [2, 2, "2026-03-10T00:00:00", 20]]),
])
def test_conditions_are_applied(ask, question, expected):
    body = ask(question)
    assert [list(row.values()) for row in body["rows"]] == expected


@pytest.mark.parametrize("question", [
    "Show revenue by country and gender",
    "Total revenue for us",
    "How much revenue did we make last month in Canada?",
    "Total revenue in March 2026 and April 2026",
    "Total revenue not in March 2026",
    "Show average revenue per user by country",
    "Show active users by country",
    "Show users by country who purchased",
    "Show daily active users for mobile",
    "Day 7 retention for mobile users",
    "How many users may have churned?",
    "Show signup cohorts by month for mobile",
])
def test_unrepresented_conditions_ask_instead_of_answering(ask, question):
    assert ask(question).get("status") == "clarification_required"


@pytest.mark.parametrize("question", [
    "Show users by country and device type",
    "Show recent orders over 100",
    "Show recent orders by country",
    "How many users purchased in March 2026?",
    "Show users who purchased in March 2026",
    "Show all orders in March 2026 except refunds",
])
def test_templates_decline_partial_matches(question):
    assert deterministic_sql(question) is None


def test_may_is_still_a_month_when_used_as_one():
    assert "2026-05-01" in deterministic_sql("Show orders in May")
    assert "2026-05-01" in deterministic_sql("Show orders for May 2026")
