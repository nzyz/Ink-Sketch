from app import app


def test_root_route_works():
    client = app.test_client()
    response = client.get('/')
    assert response.status_code == 200


def test_signup_login_and_save_project(tmp_path):
    app.config['TESTING'] = True
    app.config['DATABASE'] = str(tmp_path / 'inksketch.db')
    client = app.test_client()

    signup = client.post('/signup', data={'username': 'alice', 'password': 'secret123'}, follow_redirects=True)
    assert signup.status_code == 200

    login = client.post('/login', data={'username': 'alice', 'password': 'secret123'}, follow_redirects=True)
    assert login.status_code == 200

    save = client.post('/save_project', data={'title': 'Rose study', 'prompt': 'rose stencil', 'result_url': '/uploads/demo.png'}, follow_redirects=True)
    assert save.status_code == 200

    profile = client.get('/projects')
    assert profile.status_code == 200
    html = profile.get_data(as_text=True)
    assert 'Rose study' in html
