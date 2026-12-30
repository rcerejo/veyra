from contextlib import closing
import io
import json
import sqlite3

import openpyxl
import pytest

CUSTOMERS = 'Customer ID,Full Name,Signup Date,Country\n1,"Ann, A.",13/02/2025,US\n2,Bo,01/03/2025,CA\n3,Cy,05/05/2025,\n'
ORDERS = 'order id;customerId;Total;placed at;ref\n10;1;"$1,200.50";2025-03-01;007\n11;1;$20;2025-03-02;008\n12;3;-$5.25;2025-04-01;009\n'


@pytest.fixture
def send(client, database):
    def run(files, **params):
        files = [(n, c.encode() if isinstance(c, str) else c) for n, c in files]
        return client.post('/api/databases/import', params={'files': json.dumps([{'name': n, 'size': len(c)} for n, c in files]), **params},
            content=b''.join(c for _, c in files), headers={'content-type': 'application/octet-stream'})
    run.client, run.root = client, database.parent
    return run


def read(send, body, sql):
    with closing(sqlite3.connect(send.root / body['database']['name'])) as db:
        return db.execute(sql).fetchall()


def test_two_csv_files_become_one_linked_database(send):
    response = send([('Customers.csv', CUSTOMERS), ('orders.csv', ORDERS)])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body['notes'] == ['Imported customers (3 rows), orders (3 rows).', 'Linked orders.customer_id to customers.']
    assert read(send, body, 'SELECT * FROM customers') == [(1, 'Ann, A.', '2025-02-13', 'US'), (2, 'Bo', '2025-03-01', 'CA'), (3, 'Cy', '2025-05-05', None)]
    # Money becomes a number; a reference with leading zeros does not.
    assert read(send, body, 'SELECT * FROM orders') == [(10, 1, 1200.5, '2025-03-01', '007'), (11, 1, 20.0, '2025-03-02', '008'), (12, 3, -5.25, '2025-04-01', '009')]
    send.client.post('/api/databases/activate', json={'name': body['database']['name']})
    ask = lambda q: [list(r.values()) for r in send.client.post('/api/query', json={'question': q}).json()['rows']]
    assert ask('total by country') == [['US', 1220.5], [None, -5.25]]
    assert ask('how many customers never ordered') == [[1]]
    # A column named total is not only the word for adding up.
    assert ask('top 5 customers by total') == [[1, 1220.5], [3, -5.25]]
    assert ask('median total') == [[20]]
    assert ask('average total per customer') == [[405.0833, 1215.25, 3]]
    assert ask('total orders') == [[3]]
    assert ask('total growth month over month') == [['2025-03', 1220.5, None], ['2025-04', -5.25, -100.43]]


def test_what_could_be_misread_is_reported_and_left_as_text(send):
    body = send([('a.csv', 'day,price,big,mixed\n03/04/2025,$5,12345678901234567890,1\n05/06/2025,€6,12345678901234567891,x\n'),
                 ('b.csv', 'a_id,n\n1,2\n')]).json()
    assert read(send, body, 'SELECT day,price,big,mixed FROM a') == [('03/04/2025', '$5', '12345678901234567890', '1'), ('05/06/2025', '€6', '12345678901234567891', 'x')]
    assert any('a.day was kept as text' in n for n in body['notes']) and any('mixes currencies' in n for n in body['notes'])


def test_a_broken_link_is_not_declared(send):
    body = send([('customers.csv', CUSTOMERS), ('orders.csv', 'order_id,customer_id\n1,1\n2,99\n')]).json()
    assert body['notes'][-1] == 'orders.customer_id was not linked to customers: 1 rows name one that is not in that file.'
    assert read(send, body, 'PRAGMA foreign_key_list(orders)') == []


def test_excel_sheets_become_tables(send):
    from datetime import datetime
    book = openpyxl.Workbook()
    book.active.title = 'Users'
    for row in (['id', 'Joined', 'Score'], [1, datetime(2025, 1, 2), 1.5], [2, datetime(2025, 1, 3, 4, 5), None], [None, None, None]):
        book.active.append(row)
    book.create_sheet('Visits').append(['id', 'user_id'])
    book['Visits'].append([7, 2])
    book.create_sheet('Empty')
    content = io.BytesIO()
    book.save(content)
    body = send([('report.xlsx', content.getvalue())]).json()
    assert body['database']['name'] == 'uploads/report.db'
    assert read(send, body, 'SELECT * FROM users') == [(1, '2025-01-02', 1.5), (2, '2025-01-03T04:05:00', None)]
    assert read(send, body, 'PRAGMA foreign_key_list(visits)')[0][2:5] == ('users', 'user_id', 'id')


@pytest.mark.parametrize('name,content,reason', [
    ('a.csv', 'x,y\n1,2,3\n', 'more cells'), ('a.csv', '1,2\n3,4\n', 'column names'), ('a.csv', '\n\n', 'no rows'), ('a.csv', 'x,y\n', 'no rows'),
    ('a.pdf', '%PDF', 'cannot be imported'), ('a.xlsx', 'not a zip', 'not a readable Excel'), ('a.csv', b'a\x00\x01\x02', 'not a text file'),
])
def test_unusable_files_are_refused(send, name, content, reason):
    response = send([(name, content)])
    assert response.status_code == 422 and reason in response.json()['detail']
    assert not list((send.root / 'uploads').glob('*')) if (send.root / 'uploads').exists() else True


def test_the_file_list_must_match_the_body(send):
    for files in ('[]', 'x', '[{"name":"a.csv","size":3}]', '[{"name":"a.csv","size":-1}]'):
        assert send.client.post('/api/databases/import', params={'files': files}, content=b'a,b\n1,2', headers={'content-type': 'application/octet-stream'}).status_code == 422
    assert send.client.post('/api/databases/import', params={'files': '[{"name":"a.csv","size":7}]'}, content=b'a,b\n1,2', headers={'content-type': 'text/plain'}).status_code == 415


def test_names_cannot_escape_or_inject(send):
    body = send([('../../evil.csv', 'a"); DROP TABLE x;--,A,a\n1,2,3\n')]).json()
    assert body['database']['name'] == 'uploads/evil.db'
    assert read(send, body, 'SELECT * FROM evil') == [(1, 2, 3)]


def test_replacing_keeps_what_was_taught(send):
    client = send.client
    name = send([('customers.csv', CUSTOMERS), ('orders.csv', ORDERS)]).json()['database']['name']
    client.post('/api/databases/activate', json={'name': name})
    current = client.get('/api/context').json()
    saved = client.post('/api/context', json={k: current[k] for k in ('database', 'fingerprint', 'version')} | {'terms': [{'phrase': 'turnover', 'table': 'orders', 'column': 'total'}]})
    assert saved.status_code == 200, saved.text
    client.post('/api/saved', json={'question': 'total turnover'})
    total = lambda: client.post('/api/query', json={'question': 'total turnover'}).json()
    assert total()['rows'][0]['sum_total'] == 1215.25
    # Same shape, one more order.
    body = send([('customers.csv', CUSTOMERS), ('orders.csv', ORDERS + '13;2;$100;2025-05-01;010\n')], replace=name).json()
    assert body['database'] == {'name': name, 'size_bytes': body['database']['size_bytes'], 'active': True}
    assert body['notes'][-1].endswith('still apply.') and total()['rows'][0]['sum_total'] == 1315.25
    assert len(client.get('/api/saved').json()['questions']) == 1
    # A new column still fits.
    body = send([('customers.csv', CUSTOMERS), ('orders.csv', 'order_id,customer_id,total,tax\n1,1,50,5\n')], replace=name).json()
    assert 'still fit them' in body['notes'][-1] and total()['rows'][0]['sum_total'] == 50
    # The described column is gone, so nothing is applied until a person looks.
    body = send([('customers.csv', CUSTOMERS), ('orders.csv', 'order_id,customer_id,tax\n1,1,5\n')], replace=name).json()
    assert 'paused' in body['notes'][-1] and total()['status'] == 'clarification_required'


def test_the_wrong_file_replaces_nothing(send):
    name = send([('customers.csv', CUSTOMERS)]).json()['database']['name']
    before = (send.root / name).read_bytes()
    assert 'shares no table' in send([('orders.csv', ORDERS)], replace=name).json()['detail']
    assert send([('customers.csv', CUSTOMERS)], replace='veyra.db').status_code == 422
    assert send([('customers.csv', CUSTOMERS)], replace='../x.db').status_code == 422
    assert (send.root / name).read_bytes() == before
    assert [p.name for p in (send.root / 'uploads').iterdir()] == ['customers.db']


def test_saved_questions_belong_to_one_database(client, database):
    assert client.get('/api/saved').json() == {'questions': []}
    items = client.post('/api/saved', json={'question': 'How many users are there?'}).json()['questions']
    assert items[0]['title'] == 'How many users are there?'
    assert client.post('/api/saved', json={'question': 'how many users are there?'}).status_code == 422
    with closing(sqlite3.connect(database.parent / 'other.db')) as db:
        db.execute('CREATE TABLE t(a)')
    client.post('/api/databases/activate', json={'name': 'other.db'})
    assert client.get('/api/saved').json() == {'questions': []}
    client.post('/api/databases/activate', json={'name': database.name})
    assert client.post('/api/saved/delete', json={'id': items[0]['id']}).json() == {'questions': []}
