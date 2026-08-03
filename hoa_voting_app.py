import os
from supabase import create_client
import csv
import random
import string
import hashlib
from datetime import datetime, date
from io import StringIO, BytesIO

import psycopg2
from psycopg2.extras import RealDictCursor
from flask import (
    Flask, request, redirect, url_for,
    render_template_string, send_file,
    flash, session, abort
)

# ======================================================
# Configuration (Render + Supabase)
# ======================================================

DATABASE_URL = os.environ["DATABASE_URL"]
SECRET_KEY = os.environ.get("SECRET_KEY", "change-this-secret")
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SECRET_KEY = os.environ["SUPABASE_SECRET_KEY"]

supabase = create_client(
    SUPABASE_URL,
    SUPABASE_SECRET_KEY,
)

app = Flask(__name__)
app.secret_key = SECRET_KEY

# ======================================================
# DB helpers (NO GLOBAL CONNECTIONS)
# ======================================================

def get_conn():
    return psycopg2.connect(
        DATABASE_URL,
        cursor_factory=RealDictCursor
    )

def set_search_path(cur, schema):
    cur.execute(f"SET search_path TO {schema}, public;")

# ======================================================
# HOA context enforcement (CRITICAL)
# ======================================================

def require_hoa_schema():
    schema = session.get("hoa_schema")
    if not schema:
        abort(403)
    return schema

# ======================================================
# Utilities
# ======================================================

def generate_otp(length=6):
    chars = string.ascii_uppercase + string.digits
    return "".join(random.choice(chars) for _ in range(length))

GENESIS_HASH = "GENESIS"

def compute_vote_hash(prev_hash, erf, topic_id, option_id, weight, ts):
    payload = f"{prev_hash}|{erf}|{topic_id}|{option_id}|{weight}|{ts}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def get_logo_public_url(storage_path):

    if not storage_path:
        return ""

    try:
        response = (
            supabase
            .storage
            .from_("logos")
            .get_public_url(storage_path)
        )

        if isinstance(response, str):
            return response

        if isinstance(response, dict):
            return (
                response.get("publicUrl")
                or response.get("publicURL")
                or ""
            )

        return ""

    except Exception:
        return ""


def get_hoa_branding(schema):

    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT
            name,
            portal_title,
            brand_color,
            logo_url
        FROM public.hoas
        WHERE schema_name=%s
        """,
        (schema,)
    )

    branding = cur.fetchone()

    conn.close()

    if branding and branding["logo_url"]:
        branding["logo_url"] = get_logo_public_url(
            branding["logo_url"]
        )

    return branding

# ======================================================
# HOA + ADMIN AUTHENTICATION
# ======================================================

def resolve_admin(email, password):
    """
    Legacy-compatible admin auth:
    - Plaintext password comparison
    - HOA user must be enabled
    - HOA must be enabled
    - HOA subscription must not be expired
    Returns schema_name on success, else None
    """
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT
            u.password,
            u.enabled        AS user_enabled,
            h.schema_name,
            h.enabled        AS hoa_enabled,
            h.subscription_end
        FROM public.hoa_users u
        JOIN public.hoas h ON h.id = u.hoa_id
        WHERE u.email = %s
        """,
        (email,)
    )

    row = cur.fetchone()
    conn.close()

    if not row:
        return None

    if not row["user_enabled"]:
        return None

    if not row["hoa_enabled"]:
        return None

    if row["subscription_end"] < date.today():
        return None

    # Legacy behaviour: plaintext comparison
    if row["password"] != password:
        return None

    return row["schema_name"]

# ======================================================
# Layout Templates
# ======================================================

BASE_HEAD_ADMIN = """
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>HOA AGM Admin</title>
<style>

body {
    font-family: Arial, sans-serif;
    background: #f4f6f8;
    margin: 0;
}

.container {
    max-width: 1100px;
    margin: 30px auto;
    padding: 0 10px;
}

.navbar {
    background: #0f172a;
    padding: 14px 20px;
    border-radius: 10px;
    margin-bottom: 20px;
}

.navbar a {
    color: white;
    text-decoration: none;
    margin-right: 20px;
    font-weight: 500;
}

.navbar a:hover {
    text-decoration: underline;
}

.card {
    background: white;
    padding: 22px;
    border-radius: 10px;
    box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}

.bad {
    color: #dc2626;
    font-weight: bold;
}

.ok {
    color: #16a34a;
    font-weight: bold;
}

table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 10px;
}

th, td {
    padding: 10px;
    border-bottom: 1px solid #e5e7eb;
    text-align: left;
}

button, .btn {
    padding: 8px 14px;
    border-radius: 6px;
    border: none;
    background: #2563eb;
    color: white;
    cursor: pointer;
    text-decoration: none;
    display: inline-block;
}

button:hover, .btn:hover {
    background: #1d4ed8;
}

</style>
</head>
<body>

<div class="container">

{% if branding %}
<div class="card" style="border-top:6px solid {{ branding.brand_color }}">
<h2>{{ branding.portal_title or branding.name }}</h2>

{% if branding.logo_url %}
<img src="{{ branding.logo_url }}" style="max-height:80px">
{% endif %}
</div>
{% endif %}

<div class="navbar">
<a href="/admin">Dashboard</a>
<a href="/admin/owners">Owners</a>
<a href="/admin/owner_proxies">Owner Proxies</a>
<a href="/admin/registrations">Registrations</a>
<a href="/admin/topics">Topics</a>
<a href="/admin/developer">Developer</a>
<a href="/admin/export">Export</a>
<a href="/admin/verify">Verify</a>
<a href="/admin/settings">Settings</a>
<a href="/admin/reset">Reset</a>
<a href="/admin/logout">Logout</a>
</div>
"""

BASE_HEAD_PUBLIC = """
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>HOA AGM Voting Portal</title>
<style>

body {
    font-family: Arial, sans-serif;
    background: #f4f6f8;
    margin: 0;
}

.container {
    max-width: 700px;
    margin: 30px auto;
    padding: 0 10px;
}

.card {
    background: white;
    padding: 22px;
    border-radius: 10px;
    box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}

.bad {
    color: #dc2626;
    font-weight: bold;
}

.ok {
    color: #16a34a;
    font-weight: bold;
}

button, .btn {
    padding: 8px 14px;
    border-radius: 6px;
    border: none;
    background: #2563eb;
    color: white;
    cursor: pointer;
    text-decoration: none;
    display: inline-block;
}

button:hover, .btn:hover {
    background: #1d4ed8;
}

table {
    width: 100%;
    border-collapse: collapse;
}

th, td {
    padding: 10px;
    border-bottom: 1px solid #e5e7eb;
    text-align: left;
}

</style>
</head>
<body>

<div class="container">

{% if branding %}
<div class="card" style="border-top:6px solid {{ branding.brand_color }}">
<h2>{{ branding.portal_title or branding.name }}</h2>

{% if branding.logo_url %}
<img src="{{ branding.logo_url }}" style="max-height:80px">
{% endif %}
</div>
{% endif %}
"""

BASE_TAIL = """
</div>
</body>
</html>
"""

# ======================================================
# Voting form template (shared between GET and error re-render)
#
# When max_selections == 1 the owner sees radio buttons (single
# choice, as before). When max_selections > 1 the owner sees
# checkboxes and may pick up to that many options — this is what
# lets a topic like "Trustees" with 2 open seats be voted on as
# ONE topic instead of being split into 2 topics (which previously
# allowed the same person to effectively be voted for twice).
# ======================================================

VOTE_TOPIC_TEMPLATE = """
<div class="card">
<h2>{{ topic.title }}</h2>
{% if topic.description %}
<p>{{ topic.description }}</p>
{% endif %}

<p><strong>{{ select_label }}</strong></p>

{% if error %}
<p class="bad">{{ error }}</p>
{% endif %}

<form method="post">
{% for o in options %}
  <p>
    <label>
      <input type="{{ 'checkbox' if max_selections > 1 else 'radio' }}"
             name="option"
             value="{{ o.id }}"
             {{ '' if max_selections > 1 else 'required' }}>
      {{ o.label }}
    </label>
  </p>
{% endfor %}
<button>Submit Vote</button>
</form>
</div>
"""

# ======================================================
# Session Guards
# ======================================================

def require_admin():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

def require_voter(hoa):
    if not session.get("voter_erf"):
        return redirect(f"/vote/{hoa}/login")

# ======================================================
# Admin Login / Logout
# ======================================================

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "").strip()

        schema = resolve_admin(email, password)
        if not schema:
            return render_template_string(
                "<h3>Invalid credentials or HOA inactive</h3>"
            )

        session.clear()
        session["admin_logged_in"] = True
        session["hoa_schema"] = schema

        return redirect("/admin")

    return render_template_string("""
    <h2>Admin Login</h2>
    <form method="post">
      <p><input name="email" placeholder="Email"></p>
      <p><input type="password" name="password" placeholder="Password"></p>
      <button>Login</button>
    </form>
    """)

@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect("/admin/login")

# ======================================================
# Admin Dashboard
# ======================================================

@app.route("/admin")
def admin_dashboard():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Owners
    cur.execute("SELECT COUNT(*) AS c FROM owners")
    owners = cur.fetchone()["c"]

    # Registrations
    cur.execute("SELECT COUNT(*) AS c FROM registrations")
    registrations = cur.fetchone()["c"]

    # Owner proxies
    cur.execute("SELECT COUNT(*) AS c FROM owner_proxies")
    owner_proxies = cur.fetchone()["c"]

    # Developer proxies
    cur.execute("SELECT COUNT(*) AS c FROM developer_proxies")
    developer_proxies = cur.fetchone()["c"]

    # Developer settings
    cur.execute(
        """
        SELECT
            COALESCE(base_votes,0) AS base_votes,
            COALESCE(proxy_count,0) AS proxy_count
        FROM developer_settings
        LIMIT 1
        """
    )

    dev = cur.fetchone()

    if dev:
        developer_base_votes = dev["base_votes"]
        developer_total_weight = (
            dev["base_votes"] +
            dev["proxy_count"]
        )
    else:
        developer_base_votes = 0
        developer_total_weight = 0

    # Topics
    cur.execute("SELECT COUNT(*) AS c FROM topics")
    topics = cur.fetchone()["c"]

    # Open topics
    cur.execute(
        """
        SELECT COUNT(*) AS c
        FROM topics
        WHERE is_open=TRUE
        """
    )
    open_topics = cur.fetchone()["c"]

    cur.execute(
        """
        SELECT COUNT(*) AS c
        FROM topics
        WHERE is_open=TRUE
        AND vote_mode='AGM'
        """
    )
    open_agm_topics = cur.fetchone()["c"]

    cur.execute(
        """
        SELECT COUNT(*) AS c
        FROM topics
        WHERE is_open=TRUE
          AND vote_mode='GENERAL'
        """
    )
    open_general_topics = cur.fetchone()["c"]

    # Votes cast
    cur.execute("SELECT COUNT(*) AS c FROM votes")
    votes_cast = cur.fetchone()["c"]

    # Weighted votes cast
    cur.execute(
        """
        SELECT COALESCE(SUM(weight),0) AS total
        FROM votes
        """
    )
    weighted_votes = cur.fetchone()["total"]
    
    # Latest voting activity
    cur.execute(
        """
        SELECT
            v.erf,
            t.title,
            v.timestamp
        FROM votes v
        JOIN topics t
          ON t.id = v.topic_id
        ORDER BY v.timestamp DESC
        LIMIT 10
        """
    )

    recent_votes = cur.fetchall()

    cur.execute(
        """
        SELECT COALESCE(quorum_threshold, 50) AS quorum_threshold
        FROM public.hoas
        WHERE schema_name=%s
        """,
        (schema,)
    )

    row = cur.fetchone()

    quorum_threshold = (
        row["quorum_threshold"]
        if row else 50
    )

    conn.close()
    
# --------------------------------------------------
# Quorum calculation based on voting weight
# --------------------------------------------------

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

#
# Total eligible voting weight
#

    total_weight = owners

    cur.execute(
        """
        SELECT
            COALESCE(base_votes,0) AS base_votes,
            COALESCE(proxy_count,0) AS proxy_count,
            is_active
        FROM developer_settings
        LIMIT 1
        """
    )

    dev = cur.fetchone()

    if dev and dev["is_active"]:
        total_weight += dev["base_votes"]

#
# Registered voting weight
#

    cur.execute(
        """
        SELECT erf
        FROM registrations
        """
    )

    registered_weight = 0

    for r in cur.fetchall():
        registered_weight += compute_vote_weight(
            cur,
            r["erf"]
        )

    conn.close()

    registration_rate = 0

    if total_weight > 0:
        registration_rate = round(
            (registered_weight / total_weight) * 100,
            1
        )

    quorum_registered = registered_weight
    quorum_total = total_weight

    if registration_rate >= quorum_threshold:
        quorum_status = "YES"
    else:
        quorum_status = "NO"

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">

<h2>{{ branding.portal_title or branding.name }} — Dashboard</h2>

<p>
Public voting link:
<br>
<code>{{ url_for('vote_login', hoa=session['hoa_schema'], _external=True) }}</code>
</p>

</div>

<div class="card">

<h3>HOA Statistics</h3>

<table>

<tr>
  <td>Owners</td>
  <td>{{ owners }}</td>
</tr>

<tr>
  <td>Registrations</td>
  <td>{{ registrations }}</td>
</tr>

<tr>
  <td>Owner Proxies</td>
  <td>{{ owner_proxies }}</td>
</tr>

<tr>
  <td>Developer Base Votes</td>
  <td>{{ developer_base_votes }}</td>
</tr>

<tr>
  <td>Developer Proxies</td>
  <td>{{ developer_proxies }}</td>
</tr>

<tr>
  <td>Developer Total Weight</td>
  <td>{{ developer_total_weight }}</td>
</tr>

<tr>
  <td>Topics</td>
  <td>{{ topics }}</td>
</tr>

<tr>
  <td>Open Topics</td>
  <td>{{ open_topics }}</td>
</tr>

<tr>
  <td>Open AGM Topics</td>
  <td>{{ open_agm_topics }}</td>
</tr>

<tr>
  <td>Open GENERAL Topics</td>
  <td>{{ open_general_topics }}</td>
</tr>

<tr>
  <td>Votes Cast</td>
  <td>{{ votes_cast }}</td>
</tr>

<tr>
  <td>Weighted Votes Cast</td>
  <td>{{ weighted_votes }}</td>
</tr>

<tr>
  <td>Registration Rate</td>
  <td>{{ registration_rate }}%</td>
</tr>

</table>

</div>

<div class="card">

<h3>Quorum Monitor</h3>

<table>

<tr>
  <td>Total Eligible Voting Weight</td>
  <td>{{ quorum_total }}</td>
</tr>

<tr>
  <td>Registered Voting Weight</td>
  <td>{{ quorum_registered }}</td>
</tr>

<tr>
  <td>Registration Percentage</td>
  <td>{{ registration_rate }}%</td>
</tr>

<tr>
  <td>{{ quorum_threshold }}% Threshold Reached</td>
  <td>{{ quorum_status }}</td>
</tr>

</table>

</div>

<div class="card">

<h3>Latest Voting Activity</h3>

<table>

<tr>
  <th>ERF/UNIT</th>
  <th>Topic</th>
  <th>Time</th>
</tr>

{% for v in recent_votes %}
<tr>
  <td>{{ v.erf }}</td>
  <td>{{ v.title }}</td>
  <td>{{ v.timestamp }}</td>
</tr>
{% endfor %}

</table>

</div>

""" + BASE_TAIL,
        branding=branding,
        owners=owners,
        registrations=registrations,
        owner_proxies=owner_proxies,
        developer_proxies=developer_proxies,
        developer_base_votes=developer_base_votes,
        developer_total_weight=developer_total_weight,
        topics=topics,
        open_topics=open_topics,
        open_agm_topics=open_agm_topics,
        open_general_topics=open_general_topics,
        votes_cast=votes_cast,
        weighted_votes=weighted_votes,
        registration_rate=registration_rate,
        quorum_registered=quorum_registered,
        quorum_total=quorum_total,
        quorum_status=quorum_status,
        quorum_threshold=quorum_threshold,
        recent_votes=recent_votes
    )
    
# ======================================================
# OWNERS (CSV UPLOAD / VIEW)
# ======================================================

@app.route("/admin/owners", methods=["GET", "POST"])
def admin_owners():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    if request.method == "POST":
        file = request.files.get("file")

        if file:

            replace_all = request.form.get("replace_all") == "on"

            if replace_all:
                cur.execute("DELETE FROM owners")

            content = file.read().decode("utf-8")
            
            try:
                dialect = csv.Sniffer().sniff(
                    content[:2048],
                    delimiters=",;"
                )
                delimiter = dialect.delimiter
            except:
                delimiter = ","

            reader = csv.reader(
                StringIO(content),
                delimiter=delimiter
            )

            for row in reader:

                if not row:
                    continue

                if row[0].strip().lower() == "erf":
                    continue

                erf = row[0].strip().upper()
                name = row[1].strip() if len(row) > 1 else None
                id_number = row[2].strip() if len(row) > 2 else None

                cur.execute(
                    """
                    INSERT INTO owners (erf, name, id_number)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (erf)
                    DO UPDATE SET
                        name = EXCLUDED.name,
                        id_number = EXCLUDED.id_number
                    """,
                    (erf, name, id_number)
                )

            conn.commit()

    search = request.args.get("search", "").strip()

    if search:

        cur.execute(
            """
            SELECT *
            FROM owners
            WHERE
                erf ILIKE %s
                OR name ILIKE %s
                OR id_number ILIKE %s
            ORDER BY erf
            """,
            (
                f"%{search}%",
                f"%{search}%",
                f"%{search}%"
            )
        )

    else:

        cur.execute(
            "SELECT * FROM owners ORDER BY erf"
        )

    owners = cur.fetchall()
    owner_count = len(owners)

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Owners ({{ owner_count }})</h2>
<form method="get">

  <input
      name="search"
      placeholder="Search ERF/UNIT, Name or ID Number"
      value="{{ request.args.get('search','') }}"
  >

  <button type="submit">
      Search
  </button>

  <a href="/admin/owners" class="btn">
      Clear
  </a>

</form>

<br>

<p>
  <a href="/admin/owners/add" class="btn">
    Add Owner
  </a>

  <a href="/admin/owners/export" class="btn">
    Export Owners CSV
  </a>
</p>

<form method="post" enctype="multipart/form-data">
  <input type="file" name="file"><br><br>

  <label>
    <input type="checkbox" name="replace_all">
    Replace entire owner register
  </label><br><br>

  <button>Upload CSV</button>
</form>

<table>
<tr>
  <th>ERF/UNIT</th>
  <th>Name</th>
  <th>ID Number</th>
  <th>Actions</th>
</tr>

{% for o in owners %}
<tr>
  <td>{{ o.erf }}</td>
  <td>{{ o.name }}</td>
  <td>{{ o.id_number }}</td>
<td>
  <a href="/admin/owners/edit/{{ o.erf }}">Edit</a>
  |
  <a href="/admin/owners/delete/{{ o.erf }}"
     onclick="return confirm('Delete this owner?');">
     Delete
  </a>
</td>
</tr>
{% endfor %}

</table>
</div>
""" + BASE_TAIL,
        owners=owners,
        owner_count=owner_count,
        branding=branding
    )
    
@app.route("/admin/owners/add", methods=["GET", "POST"])
def admin_add_owner():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    error = None

    if request.method == "POST":

        erf = request.form.get("erf", "").strip().upper()
        name = request.form.get("name", "").strip()
        id_number = request.form.get("id_number", "").strip()

        if not erf:
            error = "ERF/UNIT is required"
        else:

            cur.execute(
                """
                INSERT INTO owners (erf, name, id_number)
                VALUES (%s, %s, %s)
                ON CONFLICT (erf)
                DO NOTHING
                """,
                (erf, name, id_number)
            )

            conn.commit()
            conn.close()

            return redirect("/admin/owners")

    branding = get_hoa_branding(schema)

    conn.close()

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Add Owner</h2>

{% if error %}
<p class="bad">{{ error }}</p>
{% endif %}

<form method="post">

  <p>
    <input name="erf" placeholder="ERF/UNIT">
  </p>

  <p>
    <input name="name" placeholder="Owner Name">
  </p>

  <p>
    <input name="id_number" placeholder="ID Number">
  </p>

  <button>Save Owner</button>

</form>

<br>

<a href="/admin/owners" class="btn">Back</a>

</div>
""" + BASE_TAIL,
        error=error,
        branding=branding
    )
    
@app.route("/admin/owners/edit/<erf>", methods=["GET", "POST"])
def admin_edit_owner(erf):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM owners WHERE erf=%s",
        (erf,)
    )
    owner = cur.fetchone()

    if not owner:
        conn.close()
        abort(404)

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        id_number = request.form.get("id_number", "").strip()

        cur.execute(
            """
            UPDATE owners
            SET name=%s,
                id_number=%s
            WHERE erf=%s
            """,
            (name, id_number, erf)
        )

        conn.commit()
        conn.close()

        return redirect("/admin/owners")

    branding = get_hoa_branding(schema)

    conn.close()

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">

<h2>Edit Owner</h2>

<form method="post">

<p>
ERF/UNIT<br>
<input value="{{ owner.erf }}" readonly>
</p>

<p>
Name<br>
<input name="name" value="{{ owner.name or '' }}">
</p>

<p>
ID Number<br>
<input name="id_number" value="{{ owner.id_number or '' }}">
</p>

<button>Save Changes</button>

</form>

<br>

<a href="/admin/owners" class="btn">Back</a>

</div>
""" + BASE_TAIL,
    owner=owner,
    branding=branding
    )

@app.route("/admin/owners/delete/<erf>")
def admin_delete_owner(erf):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Cannot delete if registered
    cur.execute(
        "SELECT 1 FROM registrations WHERE erf=%s",
        (erf,)
    )
    if cur.fetchone():
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">
Owner cannot be deleted because the ERF/UNIT is registered for voting.
<br><br>
<a href="/admin/owners" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    # Cannot delete if primary proxy
    cur.execute(
        "SELECT 1 FROM owner_proxies WHERE primary_erf=%s",
        (erf,)
    )
    if cur.fetchone():
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">
Owner cannot be deleted because proxy records exist.
<br><br>
<a href="/admin/owners" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    # Cannot delete if proxy holder
    cur.execute(
        "SELECT 1 FROM owner_proxies WHERE proxy_erf=%s",
        (erf,)
    )
    if cur.fetchone():
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">
Owner cannot be deleted because proxy records exist.
<br><br>
<a href="/admin/owners" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    # Cannot delete if developer proxy
    cur.execute(
        "SELECT 1 FROM developer_proxies WHERE erf=%s",
        (erf,)
    )
    if cur.fetchone():
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">
Owner cannot be deleted because developer proxy records exist.
<br><br>
<a href="/admin/owners" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    # Cannot delete if voted
    cur.execute(
        "SELECT 1 FROM votes WHERE erf=%s",
        (erf,)
    )
    if cur.fetchone():
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">
Owner cannot be deleted because voting records exist.
<br><br>
<a href="/admin/owners" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    cur.execute(
        "DELETE FROM owners WHERE erf=%s",
        (erf,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/owners")

@app.route("/admin/owners/export")
def export_owners():

    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        """
        SELECT
            erf,
            name,
            id_number
        FROM owners
        ORDER BY erf
        """
    )

    owners = cur.fetchall()

    conn.close()

    out = StringIO()

    writer = csv.writer(
        out,
        delimiter=';'
    )

    writer.writerow([
        "ERF/UNIT",
        "NAME",
        "ID_NUMBER"
    ])

    for o in owners:
        writer.writerow([
            o["erf"],
            o["name"],
            o["id_number"]
        ])

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name="owners.csv"
    )
    
# ======================================================
# REGISTRATIONS & OTP (NEGATIVE-GUARD FIXED)
# ======================================================

@app.route("/admin/registrations", methods=["GET", "POST"])
def admin_registrations():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    message = None

    if request.method == "POST":
        erf = request.form.get("erf", "").strip().upper()

        # ERF must exist in owners, except DEVELOPER
        if erf != "DEVELOPER":
            cur.execute(
                "SELECT 1 FROM owners WHERE erf=%s",
                (erf,)
            )
            owner = cur.fetchone()
            if not owner:
                conn.close()
                return render_template_string(
                    BASE_HEAD_ADMIN + """
<div class="card bad">
ERF/UNIT not found in owners list.
</div>
""" + BASE_TAIL
                )

        # BLOCK if ERF/UNIT has given proxy to someone else
        cur.execute(
            "SELECT 1 FROM owner_proxies WHERE proxy_erf=%s",
            (erf,)
        )
        proxy_given = cur.fetchone()

        # BLOCK if ERF/UNIT is a developer proxy
        cur.execute(
            "SELECT 1 FROM developer_proxies WHERE erf=%s",
            (erf,)
        )
        dev_proxy = cur.fetchone()

        if proxy_given or dev_proxy:
            conn.close()
            return render_template_string(
                BASE_HEAD_ADMIN + """
<div class="card bad">
This ERF/UNIT has given its proxy and cannot register.
</div>
""" + BASE_TAIL
            )

        # Count owner proxies automatically
        cur.execute(
            "SELECT COUNT(*) AS proxy_count FROM owner_proxies WHERE primary_erf=%s",
            (erf,)
        )
        proxy_row = cur.fetchone()
        proxy_count = proxy_row["proxy_count"] if proxy_row else 0

        otp = generate_otp()

        cur.execute(
            """
            INSERT INTO registrations (erf, proxies, otp)
            VALUES (%s, %s, %s)
            ON CONFLICT (erf)
            DO UPDATE SET
                proxies = EXCLUDED.proxies,
                otp = EXCLUDED.otp
            """,
            (erf, proxy_count, otp)
        )

        conn.commit()
        message = f"OTP for {erf}: {otp}"

    cur.execute(
        "SELECT * FROM registrations ORDER BY erf"
    )
    rows = cur.fetchall()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Registrations</h2>
{% if message %}
<p class="ok">{{ message }}</p>
{% endif %}
<form method="post">
  <input name="erf" placeholder="ERF/UNIT">
  <button>Register</button>
</form>
<table>
<tr>
  <th>ERF/UNIT</th>
  <th>Numeric Proxies</th>
  <th>OTP</th>
  <th>Action</th>
</tr>
{% for r in rows %}
<tr>
  <td>{{ r.erf }}</td>
  <td>{{ r.proxies }}</td>
  <td>{{ r.otp }}</td>

  <td>
    <form method="post"
          action="/admin/registrations/{{ r.erf }}/delete"
          style="display:inline"
          onsubmit="return confirm('Delete this registration?');">

      <button type="submit">
        Delete
      </button>

    </form>
  </td>
</tr>
{% endfor %}
</table>
</div>
""" + BASE_TAIL,
        rows=rows,
        message=message,
        branding=branding
    )

@app.route("/admin/registrations/<erf>/delete", methods=["POST"])
def admin_delete_registration(erf):

    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Protect audit trail
    cur.execute(
        """
        SELECT 1
        FROM votes
        WHERE erf=%s
        LIMIT 1
        """,
        (erf,)
    )

    if cur.fetchone():

        conn.close()

        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card bad">

<h2>Cannot Delete Registration</h2>

<p>
This ERF/UNIT has already voted and the registration
cannot be removed.
</p>

<a href="/admin/registrations" class="btn">
Back
</a>

</div>
""" + BASE_TAIL,
            branding=get_hoa_branding(schema)
        )

    # Delete registration
    cur.execute(
        """
        DELETE FROM registrations
        WHERE erf=%s
        """,
        (erf,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/registrations")

# ======================================================
# PUBLIC VOTING — LOGIN / LOGOUT (UNIFIED)
# ======================================================

@app.route("/vote/<hoa>/login", methods=["GET", "POST"])
def vote_login(hoa):

    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT schema_name
        FROM public.hoas
        WHERE schema_name = %s
        AND enabled = TRUE
        """,
        (hoa,)
    )

    row = cur.fetchone()
    conn.close()

    if not row:
        abort(403)

    schema = row["schema_name"]
    session["hoa_schema"] = schema

    if request.method == "POST":

        erf = request.form.get("erf", "").strip().upper()
        password = request.form.get("password", "").strip()
        vote_mode = request.form.get("vote_mode", "AGM").strip().upper()

        conn = get_conn()
        cur = conn.cursor()
        set_search_path(cur, schema)

        valid = False

        if vote_mode == "AGM":

            cur.execute(
                """
                SELECT 1
                FROM registrations
                WHERE erf=%s AND otp=%s
                """,
                (erf, password)
            )

            valid = cur.fetchone() is not None

        elif vote_mode == "GENERAL":

            cur.execute(
                """
                SELECT 1
                FROM owners
                WHERE erf=%s AND id_number=%s
                """,
                (erf, password)
            )

            valid = cur.fetchone() is not None

        conn.close()

        if not valid:
            branding = get_hoa_branding(schema)

            return render_template_string(
                BASE_HEAD_PUBLIC + """
<div class="card bad">
Invalid login credentials
</div>
""" + BASE_TAIL,
                branding=branding
            )

        session["voter_erf"] = erf
        session["hoa_schema"] = schema
        session["vote_mode"] = vote_mode

        return redirect(f"/vote/{hoa}")

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_PUBLIC + """
<div class="card">
<h2>Voting Login</h2>

<form method="post">

  <p>
    Voting Type<br>
    <select name="vote_mode">
      <option value="AGM">AGM</option>
      <option value="GENERAL">GENERAL</option>
    </select>
  </p>

  <p>
    <input name="erf" placeholder="ERF/UNIT">
  </p>

  <p>
    <input name="password" placeholder="OTP or ID Number">
  </p>

  <button>Login</button>

</form>
</div>
""" + BASE_TAIL,
        branding=branding
    )


@app.route("/vote/<hoa>/logout")
def vote_logout(hoa):
    session.pop("voter_erf", None)
    session.pop("vote_mode", None)
    return redirect(f"/vote/{hoa}/login")

# ======================================================
# PUBLIC VOTING — HOA SELECTION PORTAL
# ======================================================

@app.route("/vote")
def vote_portal():

    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT name, schema_name
        FROM public.hoas
        WHERE enabled = TRUE
        ORDER BY name
        """
    )

    hoas = cur.fetchall()
    conn.close()

    if not hoas:
        abort(404)

    return render_template_string(
        BASE_HEAD_PUBLIC + """
<div class="card">
<h2>Select Your HOA</h2>

<table>
<tr>
  <th>HOA Name</th>
  <th>Voting Portal</th>
</tr>

{% for h in hoas %}
<tr>
  <td>{{ h.name }}</td>
  <td>
    <a href="/vote/{{ h.schema_name }}/login">
      Enter Voting Portal
    </a>
  </td>
</tr>
{% endfor %}

</table>
</div>
""" + BASE_TAIL,
        hoas=hoas,
        branding=None
    )
    
# ======================================================
# PUBLIC VOTING — TOPIC LIST
# ======================================================

@app.route("/vote/<hoa>")
def vote_index(hoa):
    if not session.get("voter_erf"):
        return redirect(f"/vote/{hoa}/login")

    schema = session.get("hoa_schema")
    if schema != hoa:
        return redirect(f"/vote/{hoa}/login")

    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    vote_mode = session.get("vote_mode", "AGM")

    cur.execute(
        """
        SELECT * FROM topics
        WHERE is_open = TRUE
        AND vote_mode = %s
        ORDER BY id
        """,
        (vote_mode,)
    )
    topics = cur.fetchall()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_PUBLIC + """
    <div class="card">
    <h2>Open Voting Topics</h2>
<ul>
{% for t in topics %}
  <li>
    <a href="/vote/{{ hoa }}/{{ t.id }}">{{ t.title }}</a>
  </li>
{% endfor %}
</ul>
</div>
""" + BASE_TAIL,
        topics=topics,
        hoa=hoa,
        branding=branding
    )

# ======================================================
# OWNER PROXY SYSTEM (ADD / DELETE)
# ======================================================

@app.route("/admin/owner_proxies", methods=["GET", "POST"])
def admin_owner_proxies():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    error = None

    if request.method == "POST":
        primary = request.form.get("primary_erf", "").strip().upper()
        proxy = request.form.get("proxy_erf", "").strip().upper()

        if not primary or not proxy:
            error = "Both ERF/UNIT numbers are required"
        elif primary == proxy:
            error = "Cannot proxy an ERF/UNIT to itself"
        else:
            # Both must exist as owners
            cur.execute(
                "SELECT 1 FROM owners WHERE erf=%s",
                (proxy,)
            )
            p_owner = cur.fetchone()
            cur.execute(
                "SELECT 1 FROM owners WHERE erf=%s",
                (primary,)
            )
            x_owner = cur.fetchone()

            if not p_owner or not x_owner:
                error = "Both ERF/UNIT numbers must exist in owners"
            else:
                # Proxy ERF must not already be an owner proxy
                cur.execute(
                    "SELECT 1 FROM owner_proxies WHERE proxy_erf=%s",
                     (proxy,)
                )
                already_proxy = cur.fetchone()

                # Proxy ERF must not be a developer proxy
                cur.execute(
                    "SELECT 1 FROM developer_proxies WHERE erf=%s",
                    (proxy,)
                )
                dev_proxy = cur.fetchone()


                # Proxy ERF must not have voted
                cur.execute(
                    "SELECT 1 FROM votes WHERE erf=%s",
                    (proxy,)
                )
                voted = cur.fetchone()

                if already_proxy or dev_proxy or voted:
                    error = "Proxy ERF/UNIT is not eligible"
                else:
                    # STEP 1 — Insert proxy relationship
                    cur.execute(
                        """
                        INSERT INTO owner_proxies (primary_erf, proxy_erf)
                        VALUES (%s, %s)
                        """,
                        (primary, proxy)
                    )


                    # STEP 2 — Remove registration of proxy ERF if exists
                    cur.execute(
                        """
                        DELETE FROM registrations
                        WHERE erf=%s
                        """,
                        (proxy,)
                    )

                    conn.commit()

    cur.execute(
        "SELECT * FROM owner_proxies ORDER BY primary_erf"
    )
    proxies = cur.fetchall()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Owner Proxies</h2>
{% if error %}
<p class="bad">{{ error }}</p>
{% endif %}
<form method="post">
  <input name="primary_erf" placeholder="Primary ERF/UNIT">
  <input name="proxy_erf" placeholder="Proxy ERF/UNIT">
  <button>Add Proxy</button>
</form>

<table>
<tr><th>Primary ERF/UNIT</th><th>Proxy ERF/UNIT</th><th>Action</th></tr>
{% for p in proxies %}
<tr>
  <td>{{ p.primary_erf }}</td>
  <td>{{ p.proxy_erf }}</td>
  <td>
    <form method="post" action="/admin/owner_proxies/delete" style="display:inline">
      <input type="hidden" name="primary" value="{{ p.primary_erf }}">
      <input type="hidden" name="proxy" value="{{ p.proxy_erf }}">
      <button>Delete</button>
    </form>
  </td>
</tr>
{% endfor %}
</table>
</div>
""" + BASE_TAIL,
        proxies=proxies,
        error=error,
        branding=branding
    )

@app.route("/admin/owner_proxies/delete", methods=["POST"])
def admin_delete_owner_proxy():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    primary = request.form.get("primary")
    proxy = request.form.get("proxy")

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        """
        DELETE FROM owner_proxies
        WHERE primary_erf=%s AND proxy_erf=%s
        """,
        (primary, proxy)
    )

    cur.execute(
        """
        UPDATE registrations
        SET proxies = (
            SELECT COUNT(*)
            FROM owner_proxies
            WHERE primary_erf=%s
        )
        WHERE erf=%s
        """,
        (primary, primary)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/owner_proxies")

# ======================================================
# DEVELOPER SYSTEM (SETTINGS + PROXIES)
# ======================================================

@app.route("/admin/developer", methods=["GET", "POST"])
def admin_developer():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Ensure settings row exists
    cur.execute(
        "SELECT * FROM developer_settings WHERE id=1"
    )
    settings = cur.fetchone()

    if not settings:
        cur.execute(
            """
            INSERT INTO developer_settings
            (id, is_active, base_votes, proxy_count, comment)
            VALUES (1, FALSE, 0, 0, NULL)
            """
        )
        conn.commit()

        cur.execute(
            "SELECT * FROM developer_settings WHERE id=1"
        )
        settings = cur.fetchone()

    message = None
    error = None

    if request.method == "POST":
        is_active = request.form.get("is_active") == "on"
        base_votes = int(request.form.get("base_votes", "0") or 0)
        comment = request.form.get("comment")

        # Count proxies first
        cur.execute(
            "SELECT COUNT(*) AS proxy_count FROM developer_proxies"
        )
        proxy_row = cur.fetchone()
        proxy_count = proxy_row["proxy_count"] if proxy_row else 0

        # Update settings
        cur.execute(
            """
            UPDATE developer_settings
            SET is_active=%s,
                base_votes=%s,
                proxy_count=%s,
                comment=%s
            WHERE id=1
            """,
            (is_active, base_votes, proxy_count, comment)
        )

        if is_active:
            otp = generate_otp()

            cur.execute(
                """
                INSERT INTO registrations (erf, proxies, otp)
                VALUES ('DEVELOPER', %s, %s)
                ON CONFLICT (erf)
                DO UPDATE SET
                    proxies = EXCLUDED.proxies,
                    otp = EXCLUDED.otp
                """,
                (proxy_count, otp)
            )

            message = f"Developer OTP: {otp}"

        else:
            cur.execute(
                "DELETE FROM registrations WHERE erf='DEVELOPER'"
            )

        conn.commit()

        cur.execute(
            "SELECT * FROM developer_settings WHERE id=1"
        )
        settings = cur.fetchone()

    cur.execute(
        "SELECT * FROM developer_proxies ORDER BY erf"
    )
    dev_proxies = cur.fetchall()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Developer Settings</h2>
{% if message %}
<p class="ok">{{ message }}</p>
{% endif %}
{% if error %}
<p class="bad">{{ error }}</p>
{% endif %}
<form method="post">
  <label>
    <input type="checkbox" name="is_active"
      {% if settings.is_active %}checked{% endif %}>
    Enable Developer Voting
  </label><br><br>

  Base Votes:
  <input type="number" name="base_votes" value="{{ settings.base_votes }}"><br>

  Proxy Count:
  <input type="number" value="{{ settings.proxy_count }}" readonly><br>

  Comment:<br>
  <textarea name="comment">{{ settings.comment }}</textarea><br>

  <button>Save</button>
</form>
</div>

<div class="card">
<h3>Developer Proxies</h3>
<form method="post" action="/admin/developer/add-proxy">
  <input name="erf" placeholder="ERF/UNIT">
  <button>Add Developer Proxy</button>
</form>

<table>
<tr>
  <th>ERF/UNIT</th>
  <th>Action</th>
</tr>

{% for p in dev_proxies %}
<tr>
  <td>{{ p.erf }}</td>
  <td>
    <form method="post"
          action="/admin/developer/delete-proxy"
          style="display:inline"
          onsubmit="return confirm('Delete this developer proxy?');">

      <input type="hidden"
             name="erf"
             value="{{ p.erf }}">

      <button type="submit">
        Delete
      </button>

    </form>
  </td>
</tr>
{% endfor %}
</table>
</div>
""" + BASE_TAIL,
        settings=settings,
        dev_proxies=dev_proxies,
        message=message,
        error=error,
        branding=branding
    )
    
@app.route("/admin/developer/add-proxy", methods=["GET", "POST"])
def admin_add_developer_proxy():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    if request.method == "GET":
        return redirect("/admin/developer")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    erf = request.form.get("erf", "").strip().upper()
    if not erf:
        return redirect("/admin/developer")

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Must exist as owner
    cur.execute(
        "SELECT 1 FROM owners WHERE erf=%s",
        (erf,)
    )
    owner = cur.fetchone()

    if not owner:
        conn.close()
        return redirect("/admin/developer")

    # Must not be owner proxy
    cur.execute(
        "SELECT 1 FROM owner_proxies WHERE proxy_erf=%s",
        (erf,)
    )
    op = cur.fetchone()
    if op:
        conn.close()
        return redirect("/admin/developer")

    # Must not have voted
    cur.execute(
        "SELECT 1 FROM votes WHERE erf=%s",
        (erf,)
    )
    voted = cur.fetchone()
    if voted:
        conn.close()
        return redirect("/admin/developer")

    cur.execute(
        """
        INSERT INTO developer_proxies (erf)
        VALUES (%s)
        ON CONFLICT DO NOTHING
        """,
        (erf,)
    )

    # Count proxies
    cur.execute(
        "SELECT COUNT(*) AS proxy_count FROM developer_proxies"
    )
    proxy_row = cur.fetchone()
    proxy_count = proxy_row["proxy_count"] if proxy_row else 0

    # Update developer settings
    cur.execute(
        """
        UPDATE developer_settings
        SET proxy_count=%s
        WHERE id=1
        """,
        (proxy_count,)
    )

    # Update DEVELOPER registration if exists
    cur.execute(
        """
        UPDATE registrations
        SET proxies=%s
        WHERE erf='DEVELOPER'
        """,
        (proxy_count,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/developer")

@app.route("/admin/developer/delete-proxy", methods=["POST"])
def admin_delete_developer_proxy():

    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    erf = request.form.get("erf", "").strip().upper()

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    # Delete proxy
    cur.execute(
        """
        DELETE FROM developer_proxies
        WHERE erf=%s
        """,
        (erf,)
    )

    # Recalculate count
    cur.execute(
        """
        SELECT COUNT(*) AS proxy_count
        FROM developer_proxies
        """
    )

    row = cur.fetchone()
    proxy_count = row["proxy_count"] if row else 0

    # Update settings
    cur.execute(
        """
        UPDATE developer_settings
        SET proxy_count=%s
        WHERE id=1
        """,
        (proxy_count,)
    )

    # Update developer registration
    cur.execute(
        """
        UPDATE registrations
        SET proxies=%s
        WHERE erf='DEVELOPER'
        """,
        (proxy_count,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/developer")
    
# ======================================================
# VOTE WEIGHT COMPUTATION
#
# Voting Model
#
# Every owner contributes exactly one vote.
#
# Owner proxies transfer an owner's vote to another owner.
# They NEVER create additional votes.
#
# Developer base votes create additional votes and therefore
# increase the total voting entitlement.
#
# Developer proxies transfer existing owner votes to the
# developer and therefore DO NOT increase the total voting
# entitlement.
#
# This function determines ONLY the effective voting weight
# of a single voter.
#
# It does NOT determine the total voting entitlement of the HOA.
# ======================================================

def compute_vote_weight(cur, erf):
    """
    Computes total vote weight for an ERF according to legacy rules.
    """
    # Developer vote
    if erf == "DEVELOPER":
        cur.execute(
            "SELECT is_active, base_votes, proxy_count FROM developer_settings LIMIT 1"
        )
        settings = cur.fetchone()
        if not settings or not settings["is_active"]:
            return 0

        cur.execute(
            "SELECT COUNT(*) AS c FROM developer_proxies"
        )
        proxy_count = cur.fetchone()["c"]

        return (
            settings["base_votes"]
            + proxy_count
        )

    # Developer proxies cannot vote
    cur.execute(
        "SELECT 1 FROM developer_proxies WHERE erf=%s",
        (erf,)
    )
    dev_proxy = cur.fetchone()
    if dev_proxy:
        return 0

    # Owner proxies cannot vote
    cur.execute(
        "SELECT 1 FROM owner_proxies WHERE proxy_erf=%s",
        (erf,)
    )
    owner_proxy = cur.fetchone()
    if owner_proxy:
        return 0

    weight = 1

       # Numeric proxies (already includes owner proxies)
    cur.execute(
        "SELECT proxies FROM registrations WHERE erf=%s",
        (erf,)
    )
    reg = cur.fetchone()

    if reg:
        weight += reg["proxies"]

    return weight

# ======================================================
# TOPICS & OPTIONS (ADMIN)
# ======================================================

@app.route("/admin/topics", methods=["GET", "POST"])
def admin_topics():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        vote_mode = request.form.get("vote_mode", "AGM").strip().upper()

        if vote_mode not in ["AGM", "GENERAL"]:
            vote_mode = "AGM"

        try:
            max_selections = int(request.form.get("max_selections", "1"))
        except (TypeError, ValueError):
            max_selections = 1

        if max_selections < 1:
            max_selections = 1

        # Default to Private (secret ballot) unless explicitly set to Public.
        is_private = request.form.get("is_private", "1") == "1"

        if title:
            cur.execute(
                """
                INSERT INTO topics
                    (title, description, is_open, vote_mode,
                     max_selections, is_private)
                VALUES (%s, %s, FALSE, %s, %s, %s)
                """,
                (title, description, vote_mode, max_selections, is_private)
            )
            conn.commit()

    cur.execute(
        "SELECT * FROM topics ORDER BY id DESC"
    )
    topics = cur.fetchall()

    cur.execute(
        "SELECT DISTINCT topic_id FROM votes"
    )
    topics_with_votes = {row["topic_id"] for row in cur.fetchall()}

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Topics</h2>
<form method="post">
  <p><input name="title" placeholder="Topic title"></p>
  <p><textarea name="description" placeholder="Description"></textarea></p>

  <p>
    Vote Mode<br>
    <select name="vote_mode">
      <option value="AGM">AGM</option>
      <option value="GENERAL">GENERAL</option>
    </select>
  </p>

  <p>
    Maximum Selections<br>
    <input type="number" name="max_selections" value="1" min="1" style="width:80px">
    <br>
    <small>
      Number of options an owner may select in this topic
      (e.g. 2 if voting for 2 trustees). Leave as 1 for a
      normal single-choice topic.
    </small>
  </p>

  <p>
    Voting Privacy<br>
    <select name="is_private">
      <option value="1" selected>Private (secret ballot — individual votes are not shown to admin)</option>
      <option value="0">Public (admin can see which owner chose which option)</option>
    </select>
  </p>

  <button>Create Topic</button>
</form>

<table>
<tr><th>Title</th><th>Mode</th><th>Max Selections</th><th>Privacy</th><th>Status</th><th>Actions</th></tr>
{% for t in topics %}
<tr>
  <td>{{ t.title }}</td>
  <td>{{ t.vote_mode }}</td>
  <td>{{ t.max_selections }}</td>
  <td>{{ "Private" if t.is_private else "Public" }}</td>
  <td>{{ "OPEN" if t.is_open else "CLOSED" }}</td>
  <td>
<a href="/admin/topics/{{ t.id }}/options">Options</a> |

{% if not t.is_open and t.id not in topics_with_votes %}
<a href="/admin/topics/{{ t.id }}/edit">Edit</a> |
{% endif %}

{% if not t.is_private %}
<a href="/admin/topics/{{ t.id }}/voters">View Voters</a> |
{% endif %}

<a href="/admin/topics/{{ t.id }}/export">
  Export Results
</a> |

<a href="/admin/topics/{{ t.id }}/toggle">
      {{ "Close" if t.is_open else "Open" }}
    </a>

    {% if not t.is_open %}
    |
    <form method="post"
          action="/admin/topics/{{ t.id }}/delete"
          style="display:inline"
          onsubmit="return confirm('Delete this topic and all votes?');">
      <button type="submit">Delete</button>
    </form>
    {% endif %}
  </td>
</tr>
{% endfor %}
</table>
</div>
""" + BASE_TAIL,
        topics=topics,
        topics_with_votes=topics_with_votes,
        branding=branding,
    )
@app.route("/admin/topics/<int:topic_id>/edit", methods=["GET", "POST"])
def admin_edit_topic(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM topics WHERE id=%s",
        (topic_id,)
    )
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    # Settings may only be changed while the topic is closed, so an
    # owner can never vote under one rule and be counted under another.
    if topic["is_open"]:
        conn.close()
        return redirect("/admin/topics")

    # Once any votes exist, Vote Mode, Maximum Selections, and
    # especially Privacy must be locked — changing Privacy after
    # votes were cast under one expectation (secret vs attributable)
    # would break the promise owners voted under.
    cur.execute(
        "SELECT 1 FROM votes WHERE topic_id=%s LIMIT 1",
        (topic_id,)
    )
    has_votes = cur.fetchone() is not None

    if has_votes:
        conn.close()
        branding = get_hoa_branding(schema)
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card">
<h2>Edit Topic</h2>
<p class="bad">
This topic already has votes recorded, so its Vote Mode, Maximum
Selections, and Privacy settings can no longer be changed.
</p>
<a href="/admin/topics" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            branding=branding
        )

    error = None

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        vote_mode = request.form.get("vote_mode", "AGM").strip().upper()

        if vote_mode not in ["AGM", "GENERAL"]:
            vote_mode = "AGM"

        try:
            max_selections = int(request.form.get("max_selections", "1"))
        except (TypeError, ValueError):
            max_selections = 1

        if max_selections < 1:
            max_selections = 1

        is_private = request.form.get("is_private", "1") == "1"

        if not title:
            error = "Title is required"
        else:
            cur.execute(
                """
                UPDATE topics
                SET title = %s,
                    description = %s,
                    vote_mode = %s,
                    max_selections = %s,
                    is_private = %s
                WHERE id = %s
                """,
                (title, description, vote_mode,
                 max_selections, is_private, topic_id)
            )
            conn.commit()

            conn.close()
            return redirect("/admin/topics")

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Edit Topic</h2>

{% if error %}
<p class="bad">{{ error }}</p>
{% endif %}

<form method="post">
  <p>
    <input name="title" placeholder="Topic title" value="{{ topic.title }}">
  </p>
  <p>
    <textarea name="description" placeholder="Description">{{ topic.description or '' }}</textarea>
  </p>

  <p>
    Vote Mode<br>
    <select name="vote_mode">
      <option value="AGM" {{ "selected" if topic.vote_mode == "AGM" else "" }}>AGM</option>
      <option value="GENERAL" {{ "selected" if topic.vote_mode == "GENERAL" else "" }}>GENERAL</option>
    </select>
  </p>

  <p>
    Maximum Selections<br>
    <input type="number" name="max_selections" value="{{ topic.max_selections }}" min="1" style="width:80px">
    <br>
    <small>
      Number of options an owner may select in this topic
      (e.g. 2 if voting for 2 trustees).
    </small>
  </p>

  <p>
    Voting Privacy<br>
    <select name="is_private">
      <option value="1" {{ "selected" if topic.is_private else "" }}>Private (secret ballot — individual votes are not shown to admin)</option>
      <option value="0" {{ "" if topic.is_private else "selected" }}>Public (admin can see which owner chose which option)</option>
    </select>
  </p>

  <button>Save Changes</button>
</form>

<br>
<a href="/admin/topics" class="btn">Back</a>
</div>
""" + BASE_TAIL,
        topic=topic,
        error=error,
        branding=branding
    )

@app.route("/admin/topics/<int:topic_id>/toggle")
def admin_toggle_topic(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "UPDATE topics SET is_open = NOT is_open WHERE id=%s",
        (topic_id,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/topics")


@app.route("/admin/topics/<int:topic_id>/options", methods=["GET", "POST"])
def admin_topic_options(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM topics WHERE id=%s",
        (topic_id,)
    )
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    allow_add = not topic["is_open"]

    if request.method == "POST" and allow_add:
        label = request.form.get("label", "").strip()

        if label:
            cur.execute(
                """
                INSERT INTO options (topic_id, label)
                VALUES (%s, %s)
                """,
                (topic_id, label)
            )
            conn.commit()

    cur.execute(
        "SELECT * FROM options WHERE topic_id=%s ORDER BY id",
        (topic_id,)
    )
    options = cur.fetchall()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Options for: {{ topic.title }}</h2>

{% if allow_add %}
<form method="post">
  <input name="label" placeholder="Option label">
  <button>Add Option</button>
</form>
{% else %}
<p class="bad">Voting is open. Options are locked.</p>
{% endif %}

<table>
<tr><th>Option</th></tr>
{% for o in options %}
<tr>
  <td>{{ o.label }}</td>
</tr>
{% endfor %}
</table>

<br>
<a href="/admin/topics" class="btn">Back</a>
</div>
""" + BASE_TAIL,
        topic=topic,
        options=options,
        allow_add=allow_add,
        branding=branding
    )

@app.route("/admin/topics/<int:topic_id>/delete", methods=["POST"])
def admin_delete_topic(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM topics WHERE id=%s",
        (topic_id,)
    )
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    # Safety: only closed topics may be deleted
    if topic["is_open"]:
        conn.close()
        return redirect("/admin/topics")

    # Delete votes first
    cur.execute(
        "DELETE FROM votes WHERE topic_id=%s",
        (topic_id,)
    )

    # Delete options
    cur.execute(
        "DELETE FROM options WHERE topic_id=%s",
        (topic_id,)
    )

    # Delete topic
    cur.execute(
        "DELETE FROM topics WHERE id=%s",
        (topic_id,)
    )

    conn.commit()
    conn.close()

    return redirect("/admin/topics")

@app.route("/admin/topics/<int:topic_id>/export")
def export_topic_results(topic_id):

    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        """
        SELECT title
        FROM topics
        WHERE id=%s
        """,
        (topic_id,)
    )

    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    cur.execute(
        """
        SELECT
            o.label,
            COALESCE(SUM(v.weight),0) AS total_votes
        FROM options o
        LEFT JOIN votes v
            ON v.option_id = o.id
        WHERE o.topic_id=%s
        GROUP BY o.id, o.label
        ORDER BY o.id
        """,
        (topic_id,)
    )

    results = cur.fetchall()

    conn.close()

    out = StringIO()
    writer = csv.writer(out, delimiter=';')

    writer.writerow(["Topic"])
    writer.writerow([topic["title"]])
    writer.writerow([])

    writer.writerow([
        "Option",
        "Votes"
    ])

    for r in results:
        writer.writerow([
            r["label"],
            r["total_votes"]
        ])

    filename = (
        topic["title"]
        .replace(" ", "_")
        .replace("/", "_")
    )

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"{filename}.csv"
    )

def _fetch_topic_voters(cur, topic_id):
    cur.execute(
        """
        SELECT
            v.erf,
            ow.name AS owner_name,
            string_agg(o.label, ', ' ORDER BY o.id) AS choices,
            MAX(v.weight) AS weight,
            MIN(v.timestamp) AS voted_at
        FROM votes v
        JOIN options o ON o.id = v.option_id
        LEFT JOIN owners ow ON ow.erf = v.erf
        WHERE v.topic_id = %s
        GROUP BY v.erf, ow.name
        ORDER BY v.erf
        """,
        (topic_id,)
    )
    return cur.fetchall()

@app.route("/admin/topics/<int:topic_id>/voters")
def admin_topic_voters(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute("SELECT * FROM topics WHERE id=%s", (topic_id,))
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    branding = get_hoa_branding(schema)

    # Defense in depth: even if this URL is guessed or bookmarked,
    # a Private topic's individual votes are never shown.
    if topic["is_private"]:
        conn.close()
        return render_template_string(
            BASE_HEAD_ADMIN + """
<div class="card">
<h2>Voters — {{ topic.title }}</h2>
<p class="bad">
This topic is set to Private. Individual owner votes are not
available for private topics — only the aggregate totals under
"Export Results".
</p>
<a href="/admin/topics" class="btn">Back</a>
</div>
""" + BASE_TAIL,
            topic=topic,
            branding=branding
        )

    rows = _fetch_topic_voters(cur, topic_id)
    conn.close()

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Voters — {{ topic.title }}</h2>
<p class="bad">
This topic is Public. Choices below are attributable to the
ERF/UNIT that cast them.
</p>

<p>
<a href="/admin/topics/{{ topic.id }}/export-voters" class="btn">
  Export Voters CSV
</a>
</p>

<table>
<tr>
  <th>ERF/UNIT</th>
  <th>Owner</th>
  <th>Choice(s)</th>
  <th>Weight</th>
  <th>Voted At</th>
</tr>
{% for r in rows %}
<tr>
  <td>{{ r.erf }}</td>
  <td>{{ r.owner_name or "" }}</td>
  <td>{{ r.choices }}</td>
  <td>{{ r.weight }}</td>
  <td>{{ r.voted_at }}</td>
</tr>
{% endfor %}
</table>

<br>
<a href="/admin/topics" class="btn">Back</a>
</div>
""" + BASE_TAIL,
        topic=topic,
        rows=rows,
        branding=branding
    )

@app.route("/admin/topics/<int:topic_id>/export-voters")
def export_topic_voters(topic_id):
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute("SELECT * FROM topics WHERE id=%s", (topic_id,))
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    # A Private topic's individual votes can never be exported,
    # regardless of how this endpoint is reached.
    if topic["is_private"]:
        conn.close()
        abort(403)

    rows = _fetch_topic_voters(cur, topic_id)
    conn.close()

    out = StringIO()
    writer = csv.writer(out, delimiter=';')

    writer.writerow(["Topic"])
    writer.writerow([topic["title"]])
    writer.writerow([])

    writer.writerow([
        "ERF/UNIT",
        "Owner",
        "Choice(s)",
        "Weight",
        "Voted At"
    ])

    for r in rows:
        writer.writerow([
            r["erf"],
            r["owner_name"] or "",
            r["choices"],
            r["weight"],
            r["voted_at"]
        ])

    filename = (
        topic["title"]
        .replace(" ", "_")
        .replace("/", "_")
    )

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"{filename}_voters.csv"
    )
    
# ======================================================
# PUBLIC VOTING — CAST VOTE
# ======================================================

@app.route("/vote/<hoa>/<int:topic_id>", methods=["GET", "POST"])
def vote_topic(hoa, topic_id):
    if not session.get("voter_erf"):
        return redirect(f"/vote/{hoa}/login")

    schema = session.get("hoa_schema")
    if schema != hoa:
        return redirect(f"/vote/{hoa}/login")

    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        """
        SELECT * FROM topics
        WHERE id=%s AND is_open=TRUE
        """,
        (topic_id,)
    )
    topic = cur.fetchone()

    if not topic:
        conn.close()
        abort(404)

    erf = session["voter_erf"]

    # Duplicate vote prevention (legacy behaviour)
    cur.execute(
        """
        SELECT 1 FROM votes
        WHERE topic_id=%s AND erf=%s
        """,
        (topic_id, erf)
    )
    already = cur.fetchone()

    if already:
        conn.close()

        branding = get_hoa_branding(schema)

        return render_template_string(
            BASE_HEAD_PUBLIC + """
        <div class="card bad">
        You have already voted on this topic.
        </div>
        """ + BASE_TAIL,
            branding=branding
        )

    if topic["vote_mode"] == "GENERAL":
        weight = 1
    else:
        weight = compute_vote_weight(cur, erf)

    if weight <= 0:
        conn.close()

        branding = get_hoa_branding(schema)

        return render_template_string(
            BASE_HEAD_PUBLIC + """
        <div class="card bad">
        You are not eligible to vote.
        </div>
        """ + BASE_TAIL,
            branding=branding
        )

    cur.execute(
        """
        SELECT * FROM options
        WHERE topic_id=%s
        ORDER BY id
        """,
        (topic_id,)
    )
    options = cur.fetchall()

    # How many options the owner may select on this topic.
    # Defaults to 1 for normal single-choice topics.
    max_selections = topic["max_selections"] or 1
    valid_option_ids = {o["id"] for o in options}

    if request.method == "POST":
        raw_option_ids = request.form.getlist("option")

        # De-duplicate in case the same option was somehow submitted twice.
        seen = []
        for oid in raw_option_ids:
            if oid not in seen:
                seen.append(oid)
        raw_option_ids = seen

        # Reject anything that isn't a real, valid option for this topic.
        try:
            option_ids = [int(oid) for oid in raw_option_ids]
        except ValueError:
            option_ids = []

        option_ids = [oid for oid in option_ids if oid in valid_option_ids]

        error = None
        if not option_ids:
            error = "Please select at least one option."
        elif len(option_ids) > max_selections:
            error = (
                f"You may select a maximum of {max_selections} "
                f"option(s) for this topic."
            )

        if error:
            branding = get_hoa_branding(schema)
            select_label = (
                "Select up to 1 option"
                if max_selections == 1
                else f"Select up to {max_selections} options"
            )
            result = render_template_string(
                BASE_HEAD_PUBLIC + VOTE_TOPIC_TEMPLATE + BASE_TAIL,
                topic=topic,
                options=options,
                max_selections=max_selections,
                select_label=select_label,
                error=error,
                branding=branding
            )
            conn.close()
            return result

        # Hash chaining (global, deterministic).
        # Each selected option is recorded as its own vote row, all
        # carrying the voter's full weight, so results tally correctly
        # per candidate while still counting as one vote per topic.
        cur.execute(
            """
            SELECT vote_hash
            FROM votes
            ORDER BY id DESC
            LIMIT 1
            """
        )
        last = cur.fetchone()
        prev_hash = last["vote_hash"] if last else GENESIS_HASH

        for option_id in option_ids:
            ts = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")

            vote_hash = compute_vote_hash(
                prev_hash,
                erf,
                topic_id,
                option_id,
                weight,
                ts
            )

            cur.execute(
                """
                INSERT INTO votes
                    (topic_id, erf, option_id,
                     weight, prev_hash, vote_hash, timestamp)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                """,
                (topic_id, erf, option_id,
                 weight, prev_hash, vote_hash, ts)
            )

            prev_hash = vote_hash

        conn.commit()
        conn.close()
        return redirect(f"/vote/{hoa}")

    conn.close()

    branding = get_hoa_branding(schema)

    select_label = (
        "Select up to 1 option"
        if max_selections == 1
        else f"Select up to {max_selections} options"
    )

    return render_template_string(
        BASE_HEAD_PUBLIC + VOTE_TOPIC_TEMPLATE + BASE_TAIL,
        topic=topic,
        options=options,
        max_selections=max_selections,
        select_label=select_label,
        error=None,
        branding=branding
    )

# ======================================================
# VERIFY CRYPTOGRAPHIC VOTE LEDGER (ADMIN)
# ======================================================

@app.route("/admin/verify")
def admin_verify():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM votes ORDER BY id"
    )
    votes = cur.fetchall()

    prev_hash = GENESIS_HASH
    tampered = False

    for v in votes:
        ts = v["timestamp"]

        if isinstance(ts, str):
            hash_ts = ts
        else:
            hash_ts = ts.strftime("%Y-%m-%dT%H:%M:%S.%f")

        expected = compute_vote_hash(
            prev_hash,
            v["erf"],
            v["topic_id"],
            v["option_id"],
            v["weight"],
            hash_ts
        )

        if expected != v["vote_hash"]:
            tampered = True
            break

        prev_hash = v["vote_hash"]

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Vote Ledger Verification</h2>
{% if tampered %}
<p class="bad">TAMPER DETECTED — vote chain is invalid.</p>
{% else %}
<p class="ok">OK — vote chain is intact.</p>
{% endif %}
</div>
""" + BASE_TAIL,
        tampered=tampered,
        branding=branding
    )

# ======================================================
# EXPORTS (CSV)
# ======================================================

@app.route("/admin/export")
def admin_export():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">
<h2>Exports</h2>
<ul>
  <li><a href="/admin/export/results">Voting Results</a></li>
  <li><a href="/admin/export/developer">Developer Profile</a></li>
  <li><a href="/admin/export/registrations">Registrations / Quorum</a></li>
</ul>
</div>
""" + BASE_TAIL,
        branding=branding
    )

@app.route("/admin/export/results")
def export_results():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        """
        SELECT
            t.title AS topic,
            o.label AS option,
            SUM(v.weight) AS total_votes
        FROM votes v
        JOIN topics t ON t.id = v.topic_id
        JOIN options o ON o.id = v.option_id
        GROUP BY t.title, o.label
        ORDER BY t.title
        """
    )
    rows = cur.fetchall()

    conn.close()

    out = StringIO()
    writer = csv.writer(out, delimiter=';')
    writer.writerow(["Topic", "Option", "Total Votes"])
    for r in rows:
        writer.writerow([r["topic"], r["option"], r["total_votes"]])

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name="voting_results.csv"
    )

@app.route("/admin/export/developer")
def export_developer():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT * FROM developer_settings WHERE id=1"
    )
    settings = cur.fetchone()

    cur.execute(
        "SELECT erf FROM developer_proxies ORDER BY erf"
    )
    proxies = cur.fetchall()

    conn.close()

    proxy_list = ",".join([p["erf"] for p in proxies])

    total_weight = (
        settings["base_votes"]
        + settings["proxy_count"]
        + len(proxies)
        if settings["is_active"] else 0
    )

    out = StringIO()
    writer = csv.writer(out, delimiter=';')
    writer.writerow([
        "Base Votes",
        "Configured Proxy Count",
        "Actual Proxy ERF/UNITs",
        "Total Weight",
        "Comment"
    ])
    writer.writerow([
        settings["base_votes"],
        settings["proxy_count"],
        proxy_list,
        total_weight,
        settings["comment"]
    ])

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name="developer_profile.csv"
    )

@app.route("/admin/export/registrations")
def export_registrations():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()
    set_search_path(cur, schema)

    cur.execute(
        "SELECT erf, proxies FROM registrations ORDER BY erf"
    )
    regs = cur.fetchall()

    out = StringIO()
    writer = csv.writer(out, delimiter=';')

    writer.writerow([
        "ERF/UNIT",
        "Numeric Proxies",
        "Eligible",
        "Effective Weight"
    ])

    total_weight = 0

    for r in regs:

        numeric = r["proxies"] or 0

        weight = compute_vote_weight(cur, r["erf"])

        eligible = "Y" if weight > 0 else "N"

        total_weight += weight

        writer.writerow([
            r["erf"],
            numeric,
            eligible,
            weight
        ])

    writer.writerow([])
    writer.writerow(["TOTAL", "", "", total_weight])

    conn.close()

    return send_file(
        BytesIO(out.getvalue().encode()),
        mimetype="text/csv",
        as_attachment=True,
        download_name="registrations_quorum.csv"
    )

# ======================================================
# HOA SETTINGS
# ======================================================

@app.route("/admin/settings", methods=["GET", "POST"])
def admin_settings():

    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    conn = get_conn()
    cur = conn.cursor()

    if request.method == "POST":

        quorum_threshold = int(
            request.form.get("quorum_threshold", "50")
        )

        cur.execute(
            """
            UPDATE public.hoas
            SET quorum_threshold=%s
            WHERE schema_name=%s
            """,
            (quorum_threshold, schema)
        )

        conn.commit()

    cur.execute(
        """
        SELECT
            name,
            portal_title,
            quorum_threshold
        FROM public.hoas
        WHERE schema_name=%s
        """,
        (schema,)
    )

    hoa = cur.fetchone()

    conn.close()

    branding = get_hoa_branding(schema)

    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card">

<h2>System Settings</h2>

<p>
Configure the voting rules for this HOA.
</p>

<form method="post">

<p>
Quorum Threshold (%)
<br>
<input
    type="number"
    name="quorum_threshold"
    min="1"
    max="100"
    value="{{ hoa.quorum_threshold or 50 }}">
</p>

<button>Save Settings</button>

</form>

</div>
""" + BASE_TAIL,
        hoa=hoa,
        branding=branding
    )

# ======================================================
# RESET HOA DATA (ADMIN ONLY)
# ======================================================

@app.route("/admin/reset", methods=["GET", "POST"])
def admin_reset():
    if not session.get("admin_logged_in"):
        return redirect("/admin/login")

    schema = session.get("hoa_schema")
    if not schema:
        abort(403)

    if request.method == "POST":
        conn = get_conn()
        cur = conn.cursor()
        set_search_path(cur, schema)

        cur.execute("""
            TRUNCATE
                owners,
                registrations,
                owner_proxies,
                developer_proxies,
                topics,
                options,
                votes
            RESTART IDENTITY
        """)

        cur.execute("""
            UPDATE developer_settings
            SET is_active=FALSE,
                base_votes=0,
                proxy_count=0,
                comment=NULL
            WHERE id=1
        """)

        conn.commit()
        conn.close()
        return redirect("/admin")

    branding = get_hoa_branding(schema)
    return render_template_string(
        BASE_HEAD_ADMIN + """
<div class="card bad">
<h2>RESET HOA DATA</h2>
<p>This will permanently delete all HOA voting data.</p>
<form method="post">
  <button>Confirm Reset</button>
</form>
</div>
""" + BASE_TAIL,
branding=branding
)

# ======================================================
# RENDER / LOCAL STARTUP
# ======================================================

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
