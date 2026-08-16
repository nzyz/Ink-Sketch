import os
import uuid
import base64
import io
import sys
import importlib
import sqlite3
import requests
from datetime import datetime
from dotenv import load_dotenv
from flask import Flask, render_template, request, Response, send_from_directory, url_for, redirect, session
from werkzeug.security import generate_password_hash, check_password_hash

load_dotenv()

try:
    import replicate
except Exception:
    replicate = None

from PIL import Image
try:
    import cv2
    import numpy as np
except Exception:
    cv2 = None
    np = None

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'dev-secret-key-change-me')
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(__file__), 'uploads')
app.config['DATABASE'] = os.path.join(os.path.dirname(__file__), 'inksketch.db')
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

REPLICATE_MODEL = os.getenv('REPLICATE_MODEL', 'OWNER/MODEL:VERSION')
REPLICATE_EDIT_MODEL = os.getenv('REPLICATE_EDIT_MODEL', REPLICATE_MODEL)

client = None
if replicate is not None:
    try:
        token = os.getenv('REPLICATE_API_TOKEN')
        client = replicate.Client(api_token=token) if token else replicate.Client()
    except Exception:
        client = None


def ensure_schema(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            prompt TEXT NOT NULL,
            result_url TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    ''')
    conn.commit()


def get_db_connection():
    conn = sqlite3.connect(app.config['DATABASE'])
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


def get_current_user():
    user_id = session.get('user_id')
    if not user_id:
        return None
    conn = get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
    conn.close()
    return user


@app.route('/')
def index():
    user = get_current_user()
    projects = []
    if user:
        conn = get_db_connection()
        projects = conn.execute(
            'SELECT * FROM projects WHERE user_id = ? ORDER BY created_at DESC LIMIT 10',
            (user['id'],)
        ).fetchall()
        conn.close()
    return render_template('index.html', result_url=None, error=None, current_user=user, projects=projects)


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if not username or not password:
            return render_template('auth.html', mode='signup', error='Username and password are required.', current_user=get_current_user())

        conn = get_db_connection()
        existing = conn.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()
        if existing:
            conn.close()
            return render_template('auth.html', mode='signup', error='That username is already in use.', current_user=get_current_user())

        conn.execute(
            'INSERT INTO users (username, password_hash) VALUES (?, ?)',
            (username, generate_password_hash(password))
        )
        conn.commit()
        user_id = conn.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()['id']
        conn.close()
        session['user_id'] = user_id
        return redirect(url_for('index'))

    return render_template('auth.html', mode='signup', error=None, current_user=get_current_user())


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            return redirect(url_for('index'))
        return render_template('auth.html', mode='login', error='Invalid username or password.', current_user=get_current_user())

    return render_template('auth.html', mode='login', error=None, current_user=get_current_user())


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))


@app.route('/projects')
def projects():
    user = get_current_user()
    if not user:
        return redirect(url_for('login'))

    conn = get_db_connection()
    rows = conn.execute(
        'SELECT * FROM projects WHERE user_id = ? ORDER BY created_at DESC',
        (user['id'],)
    ).fetchall()
    conn.close()
    return render_template('projects.html', projects=rows, current_user=user)


@app.route('/save_project', methods=['POST'])
def save_project():
    user = get_current_user()
    if not user:
        return redirect(url_for('login'))

    title = request.form.get('title', '').strip() or 'Untitled stencil'
    prompt = request.form.get('prompt', '').strip()
    result_url = request.form.get('result_url', '').strip()
    if not prompt or not result_url:
        return redirect(url_for('index'))

    conn = get_db_connection()
    conn.execute(
        'INSERT INTO projects (user_id, title, prompt, result_url) VALUES (?, ?, ?, ?)',
        (user['id'], title, prompt, result_url)
    )
    conn.commit()
    conn.close()
    return redirect(url_for('projects'))


@app.route('/generate', methods=['POST'])
def generate():
    prompt = request.form.get('prompt', '').strip()
    if not prompt:
        return render_template('index.html', error='Please provide a prompt.', current_user=get_current_user(), projects=[])

    inputs = {"prompt": prompt}

    ref = request.files.get('reference')
    if ref and ref.filename:
        fname = f"{uuid.uuid4().hex}_{ref.filename}"
        fpath = os.path.join(app.config['UPLOAD_FOLDER'], fname)
        ref.save(fpath)
        inputs['image'] = open(fpath, 'rb')

    if client is None:
        return render_template('index.html', error='Replicate client not available. Install the replicate package and set REPLICATE_API_TOKEN.')

    try:
        output = client.run(REPLICATE_MODEL, input=inputs)
        if isinstance(output, list) and output:
            result_url = output[0]
        elif isinstance(output, str):
            result_url = output
        else:
            result_url = str(output)
    except Exception as e:
        return render_template('index.html', error=str(e))

    try:
        local_fname = save_processed_stencil_from_url(result_url)
        result_url = url_for('uploaded_file', filename=local_fname)
    except Exception:
        pass

    return render_template('index.html', result_url=result_url, error=None)


@app.route('/edit', methods=['POST'])
def edit():
    edit_prompt = request.form.get('edit_prompt', '').strip()
    image_url = request.form.get('image_url', '').strip()
    if not edit_prompt:
        return render_template('index.html', result_url=image_url, error='Please provide an edit prompt.')
    if not image_url:
        return render_template('index.html', result_url=None, error='No image URL provided to edit.')

    if client is None:
        return render_template('index.html', result_url=image_url, error='Replicate client not available. Install the replicate package and set REPLICATE_API_TOKEN.')

    try:
        resp = requests.get(image_url, timeout=15)
        resp.raise_for_status()
        fname = f"edit_{uuid.uuid4().hex}.png"
        fpath = os.path.join(app.config['UPLOAD_FOLDER'], fname)
        with open(fpath, 'wb') as f:
            f.write(resp.content)

        inputs = {"image": open(fpath, 'rb'), "prompt": edit_prompt}
        output = client.run(REPLICATE_EDIT_MODEL, input=inputs)
        if isinstance(output, list) and output:
            new_result_url = output[0]
        elif isinstance(output, str):
            new_result_url = output
        else:
            new_result_url = str(output)
    except Exception as e:
        return render_template('index.html', result_url=image_url, error=f'Edit failed: {e}')

    try:
        local_fname = save_processed_stencil_from_url(new_result_url)
        new_result_url = url_for('uploaded_file', filename=local_fname)
    except Exception:
        pass

    return render_template('index.html', result_url=new_result_url, error=None)


@app.route('/download_svg')
def download_svg():
    image_url = request.args.get('image_url')
    if not image_url:
        return "image_url missing", 400

    try:
        resp = requests.get(image_url, timeout=15)
        resp.raise_for_status()
        img_bytes = resp.content
        img = Image.open(io.BytesIO(img_bytes))
        width, height = img.size

        out = io.BytesIO()
        img.save(out, format='PNG')
        png_data = out.getvalue()
        b64 = base64.b64encode(png_data).decode('ascii')

        svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <image href="data:image/png;base64,{b64}" width="{width}" height="{height}" />
</svg>
'''

        return Response(svg, mimetype='image/svg+xml', headers={
            'Content-Disposition': 'attachment; filename="stencil.svg"'
        })
    except Exception as e:
        return f"Failed to fetch/convert image: {e}", 500


def raster_to_vector_svg_from_bytes(img_bytes, area_threshold=200, approx_factor=0.01):
    if cv2 is None or np is None:
        raise RuntimeError('opencv-python and numpy are required for vectorization')

    arr = np.frombuffer(img_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise RuntimeError('Failed to decode image')

    if img.ndim == 3 and img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

    height, width = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bw_inv = 255 - bw
    contours_info = cv2.findContours(bw_inv, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours_info) == 2:
        contours, _ = contours_info
    else:
        _, contours, _ = contours_info

    paths = []
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < area_threshold:
            continue
        arc_len = cv2.arcLength(cnt, True)
        eps = approx_factor * arc_len
        approx = cv2.approxPolyDP(cnt, eps, True)
        pts = approx.reshape(-1, 2)
        if pts.size == 0:
            continue
        d = f'M {pts[0][0]} {pts[0][1]}'
        for (x, y) in pts[1:]:
            d += f' L {x} {y}'
        d += ' Z'
        paths.append(d)

    svg_paths = '\n'.join([f'<path d="{p}" fill="#000" stroke="none"/>' for p in paths])
    svg = f'<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n{svg_paths}\n</svg>'
    return svg, width, height


@app.route('/download_vector_svg')
def download_vector_svg():
    image_url = request.args.get('image_url')
    if not image_url:
        return "image_url missing", 400

    if cv2 is None or np is None:
        return "Server missing dependencies for vectorization (opencv-python, numpy)", 500

    try:
        resp = requests.get(image_url, timeout=15)
        resp.raise_for_status()
        svg, _, _ = raster_to_vector_svg_from_bytes(resp.content)
        return Response(svg, mimetype='image/svg+xml', headers={
            'Content-Disposition': 'attachment; filename="stencil_vector.svg"'
        })
    except Exception as e:
        return f"Vectorization failed: {e}", 500


@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


def save_processed_stencil_from_url(image_url, thickness=2):
    resp = requests.get(image_url, timeout=15)
    resp.raise_for_status()
    img_bytes = resp.content
    arr = np.frombuffer(img_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise RuntimeError('Failed to decode image')

    if img.ndim == 3 and img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.medianBlur(gray, 5)
    edges = cv2.Canny(blur, 50, 150)
    k = max(1, int(thickness))
    kernel = np.ones((k, k), np.uint8)
    iterations = max(1, k // 2)
    dilated = cv2.dilate(edges, kernel, iterations=iterations)
    final = 255 - dilated
    _, final_bin = cv2.threshold(final, 127, 255, cv2.THRESH_BINARY)

    fname = f"stencil_{uuid.uuid4().hex}.png"
    fpath = os.path.join(app.config['UPLOAD_FOLDER'], fname)
    Image.fromarray(final_bin).convert('L').save(fpath, format='PNG')
    return fname


@app.route('/reprocess', methods=['POST'])
def reprocess():
    image_url = request.form.get('image_url')
    thickness_raw = request.form.get('thickness', '2')
    try:
        thickness = int(float(thickness_raw))
    except Exception:
        thickness = 2

    if not image_url:
        return render_template('index.html', result_url=None, error='No image URL provided to reprocess.')

    try:
        local_fname = save_processed_stencil_from_url(image_url, thickness=thickness)
        result_url = url_for('uploaded_file', filename=local_fname)
    except Exception as e:
        return render_template('index.html', result_url=image_url, error=f'Reprocessing failed: {e}')

    return render_template('index.html', result_url=result_url, error=None)


if __name__ == '__main__':
    required = [
        ("PIL", "Pillow"),
        ("cv2", "opencv-python"),
        ("numpy", "numpy"),
        ("replicate", "replicate"),
        ("flask", "flask"),
        ("requests", "requests"),
    ]
    missing = []
    for mod, pkg in required:
        try:
            importlib.import_module(mod)
        except Exception:
            missing.append(pkg)
    if missing:
        print("Missing required Python packages:", ", ".join(missing))
        print("Install them with: pip install -r requirements.txt")
        sys.exit(1)

    port = int(os.getenv('PORT', '5000'))
    debug = os.getenv('FLASK_DEBUG', '0') == '1'
    app.run(host='0.0.0.0', port=port, debug=debug)
