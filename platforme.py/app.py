import sqlite3, os, random, string, smtplib, ssl, sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, g
from werkzeug.security import generate_password_hash, check_password_hash

# Force UTF-8 on Windows console (avoids emoji encoding errors)
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "collabwork-pro-2026")
DATABASE = os.path.join(os.path.dirname(__file__), "collabwork.db")

DEPARTMENTS = ["Mecanique", "Procede", "Electrique",
               "Thermique", "Simulation", "Informatique", "Autre"]

# ════════════════════════════════════════════════════
#  DATABASE
# ════════════════════════════════════════════════════
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE, detect_types=sqlite3.PARSE_DECLTYPES)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    db = g.pop("db", None)
    if db:
        db.close()

def init_db():
    db = sqlite3.connect(DATABASE)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name    TEXT NOT NULL,
            last_name     TEXT NOT NULL,
            email         TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role          TEXT NOT NULL DEFAULT 'personal',
            account_type  TEXT NOT NULL DEFAULT 'personal',
            department    TEXT,
            mission       TEXT,
            phone         TEXT,
            created_at    TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS teams (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            leader_id  INTEGER NOT NULL REFERENCES users(id),
            room_code  TEXT UNIQUE,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS team_members (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id   INTEGER NOT NULL REFERENCES teams(id),
            user_id   INTEGER NOT NULL REFERENCES users(id),
            joined_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS invitations (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            code          TEXT UNIQUE NOT NULL,
            team_id       INTEGER NOT NULL REFERENCES teams(id),
            leader_id     INTEGER NOT NULL REFERENCES users(id),
            invited_email TEXT NOT NULL,
            status        TEXT NOT NULL DEFAULT 'pending',
            expires_at    TEXT NOT NULL,
            created_at    TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id     INTEGER NOT NULL REFERENCES teams(id),
            title       TEXT NOT NULL,
            description TEXT,
            assigned_to INTEGER REFERENCES users(id),
            status      TEXT NOT NULL DEFAULT 'to_do',
            start_date  TEXT,
            end_date    TEXT,
            created_by  INTEGER NOT NULL REFERENCES users(id),
            created_at  TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS workspace_chat (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id    INTEGER NOT NULL REFERENCES teams(id),
            user_id    INTEGER NOT NULL REFERENCES users(id),
            message    TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (team_id) REFERENCES teams(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS reports (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id    INTEGER NOT NULL REFERENCES teams(id),
            author_id  INTEGER NOT NULL REFERENCES users(id),
            title      TEXT NOT NULL,
            content    TEXT,
            status     TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL REFERENCES users(id),
            type       TEXT NOT NULL DEFAULT 'info',
            message    TEXT NOT NULL,
            link       TEXT,
            is_read    INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
    """)
    db.commit()
    db.close()

# ════════════════════════════════════════════════════
#  HELPERS
# ════════════════════════════════════════════════════
def gen_invite_code():
    chars = string.ascii_uppercase + string.digits
    while True:
        code = "COLLAB-" + "".join(random.choices(chars, k=5))
        row = get_db().execute("SELECT id FROM invitations WHERE code=?", (code,)).fetchone()
        if not row:
            return code

def gen_room_code():
    chars = string.ascii_uppercase + string.digits
    db = sqlite3.connect(DATABASE)
    while True:
        code = "ROOM-" + "".join(random.choices(chars, k=6))
        row = db.execute("SELECT id FROM teams WHERE room_code=?", (code,)).fetchone()
        if not row:
            db.close()
            return code

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Veuillez vous connecter.", "error")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def leader_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get("role") != "leader":
            flash("Acces reserve aux Leaders.", "error")
            return redirect(url_for("dashboard"))
        return f(*args, **kwargs)
    return decorated

# ════════════════════════════════════════════════════
#  EMAIL
# ════════════════════════════════════════════════════
def send_invitation_email(to_email, leader_name, team_name, invite_code, room_code, join_url,
                          custom_message="", invited_role="engineer"):
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", 587))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_pass = os.environ.get("SMTP_PASS", "")
    from_name = os.environ.get("SMTP_FROM_NAME", "CollabWork Pro")

    # Console fallback when SMTP not configured
    if not smtp_user or smtp_user == "your-email@gmail.com":
        sep = "=" * 60
        print(f"\n{sep}")
        print(f"[EMAIL SIMULE] -> {to_email}")
        print(f"  De           : {leader_name} ({team_name})")
        print(f"  Code invite  : {invite_code}")
        print(f"  Code Room    : {room_code}")
        print(f"  Lien         : {join_url}")
        print(f"{sep}\n")
        return True, "simulated"

    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#0f172a;font-family:Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#0f172a;padding:40px 0;">
    <tr><td align="center">
      <table width="560" cellpadding="0" cellspacing="0"
             style="background:#0b1120;border-radius:24px;border:1px solid rgba(139,92,246,0.25);overflow:hidden;">
        <tr>
          <td style="background:linear-gradient(135deg,#1e3a8a,#312e81);padding:32px;text-align:center;">
            <span style="color:#fff;font-size:22px;font-weight:900;">CollabWork <span style="color:#a78bfa;">Pro</span></span>
            <p style="color:#93c5fd;font-size:13px;margin:10px 0 0;">Invitation a rejoindre une equipe</p>
          </td>
        </tr>
        <tr>
          <td style="padding:36px 40px;">
            <h2 style="color:#f1f5f9;font-size:22px;font-weight:800;margin:0 0 10px;">
              Vous avez ete invite !
            </h2>
            <p style="color:#94a3b8;font-size:15px;line-height:1.6;margin:0 0 24px;">
              <strong style="color:#e2e8f0;">{leader_name}</strong> vous invite a rejoindre
              <strong style="color:#e2e8f0;">{team_name}</strong> sur CollabWork Pro.
            </p>
            <div style="background:#1e293b;border-radius:14px;padding:20px;margin:0 0 24px;border:1px solid rgba(255,255,255,0.06);">
              <p style="color:#64748b;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 14px;">Vos codes d'acces</p>
              <p style="color:#94a3b8;font-size:12px;margin:0 0 4px;">Code d'invitation :</p>
              <span style="font-family:monospace;font-size:20px;font-weight:900;color:#a78bfa;background:rgba(139,92,246,.15);padding:8px 16px;border-radius:8px;display:inline-block;letter-spacing:3px;">{invite_code}</span>
              <p style="color:#94a3b8;font-size:12px;margin:16px 0 4px;">Code Room (pour entrer dans l'espace) :</p>
              <span style="font-family:monospace;font-size:20px;font-weight:900;color:#34d399;background:rgba(52,211,153,.12);padding:8px 16px;border-radius:8px;display:inline-block;letter-spacing:3px;">{room_code}</span>
            </div>
            <div style="text-align:center;margin:0 0 24px;">
              <a href="{join_url}" style="display:inline-block;background:linear-gradient(135deg,#7c3aed,#6d28d9);color:#fff;text-decoration:none;padding:14px 40px;border-radius:12px;font-weight:800;font-size:15px;">
                Creer mon compte et rejoindre l'equipe
              </a>
            </div>
            <p style="color:#475569;font-size:12px;line-height:1.6;margin:0;">
              Ce lien expire dans <strong style="color:#64748b;">72 heures</strong>.
            </p>
          </td>
        </tr>
        <tr>
          <td style="padding:16px 40px;border-top:1px solid rgba(255,255,255,0.05);text-align:center;">
            <p style="color:#334155;font-size:11px;margin:0;">CollabWork Pro - Tous droits reserves</p>
          </td>
        </tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[CollabWork Pro] {leader_name} vous invite a rejoindre {team_name}"
        msg["From"]    = f"{from_name} <{smtp_user}>"
        msg["To"]      = to_email
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        ctx = ssl.create_default_context()
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, to_email, msg.as_string())
        return True, "sent"
    except Exception as e:
        print(f"[EMAIL ERROR] {e}")
        return False, str(e)

# ════════════════════════════════════════════════════
#  PUBLIC ROUTES
# ════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("workspace"))
    acc_type = request.args.get("type", "personal")

    if request.method == "POST":
        fn       = request.form.get("first_name", "").strip()
        ln       = request.form.get("last_name",  "").strip()
        email    = request.form.get("email",       "").strip().lower()
        pwd      = request.form.get("password",    "").strip()
        confirm  = request.form.get("confirm",     "").strip()
        acc_type = request.form.get("acc_type",    "personal")

        errors = []
        if not all([fn, ln, email, pwd]):
            errors.append("Tous les champs sont obligatoires.")
        if pwd != confirm:
            errors.append("Les mots de passe ne correspondent pas.")
        if len(pwd) < 6:
            errors.append("Mot de passe trop court (6 min).")
        db = get_db()
        if db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
            errors.append("Email deja utilise.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("register.html", acc_type=acc_type)

        role = "leader" if acc_type == "team" else "personal"
        cur  = db.execute(
            "INSERT INTO users (first_name,last_name,email,password_hash,role,account_type) VALUES (?,?,?,?,?,?)",
            (fn, ln, email, generate_password_hash(pwd), role, acc_type))
        uid = cur.lastrowid

        if role == "leader":
            room_code = gen_room_code()
            t   = db.execute("INSERT INTO teams (name,leader_id,room_code) VALUES (?,?,?)",
                             (f"Equipe de {fn} {ln}", uid, room_code))
            tid = t.lastrowid
            db.execute("INSERT INTO team_members (team_id,user_id) VALUES (?,?)", (tid, uid))
            db.commit()
            session.update({"user_id": uid, "email": email,
                            "name": f"{fn} {ln}", "role": role, "team_id": tid})
            flash(f"Equipe creee ! Code Room : {room_code}", "success")
            return redirect(url_for("dashboard"))
        else:
            db.commit()
            flash("Compte cree ! Connectez-vous.", "success")
            return redirect(url_for("login"))

    return render_template("register.html", acc_type=acc_type)


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard") if session.get("role") in ("leader", "engineer") else url_for("index"))

    if request.method == "POST":
        email = request.form.get("email",    "").strip().lower()
        pwd   = request.form.get("password", "").strip()
        db    = get_db()
        user  = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

        if user and check_password_hash(user["password_hash"], pwd):
            tid = None
            if user["role"] == "leader":
                t = db.execute("SELECT id FROM teams WHERE leader_id=?", (user["id"],)).fetchone()
                tid = t["id"] if t else None
            elif user["role"] == "engineer":
                t = db.execute("SELECT team_id FROM team_members WHERE user_id=?", (user["id"],)).fetchone()
                tid = t["team_id"] if t else None

            session.update({"user_id": user["id"], "email": user["email"],
                            "name": f"{user['first_name']} {user['last_name']}",
                            "role": user["role"], "team_id": tid})
            flash(f"Bienvenue, {user['first_name']} !", "success")
            return redirect(url_for("dashboard") if user["role"] in ("leader", "engineer") else url_for("index"))

        flash("Email ou mot de passe incorrect.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Vous etes deconnecte. A bientot !", "info")
    return redirect(url_for("index"))


# ════════════════════════════════════════════════════
#  WORKSPACE
# ════════════════════════════════════════════════════
@app.route("/dashboard/workspace")
@login_required
def workspace():
    db      = get_db()
    role    = session.get("role")
    tid     = session.get("team_id")
    team, members, pending = None, [], []

    if tid:
        team = db.execute("SELECT * FROM teams WHERE id=?", (tid,)).fetchone()
        members = db.execute("""
            SELECT u.id, u.first_name, u.last_name, u.email,
                   u.role, u.department, u.mission, u.phone, u.created_at,
                   tm.joined_at
            FROM team_members tm
            JOIN users u ON u.id = tm.user_id
            WHERE tm.team_id = ?
            ORDER BY u.role DESC, tm.joined_at ASC
        """, (tid,)).fetchall()

        if role == "leader":
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            db.execute("""UPDATE invitations SET status='expired'
                          WHERE team_id=? AND status='pending' AND expires_at<?""",
                       (tid, now_str))
            db.commit()
            pending = db.execute("""
                SELECT * FROM invitations
                WHERE team_id=? AND status='pending'
                ORDER BY created_at DESC
            """, (tid,)).fetchall()

    return render_template("dashboard/workspace.html",
                           team=team, members=members, pending=pending, role=role)



# ════════════════════════════════════════════════════
#  INVITE MEMBER
# ════════════════════════════════════════════════════
@app.route("/invite", methods=["POST"])
@login_required
@leader_required
def invite():
    db             = get_db()
    tid            = session["team_id"]
    lid            = session["user_id"]
    invited_email  = request.form.get("invited_email",  "").strip().lower()
    invited_role   = request.form.get("invited_role",   "engineer").strip()
    custom_message = request.form.get("custom_message", "").strip()
    back           = request.referrer or url_for("dashboard")

    if not invited_email:
        flash("Email requis.", "error"); return redirect(back)
    if invited_email == session["email"]:
        flash("Vous ne pouvez pas vous inviter.", "error"); return redirect(back)
    if db.execute("""SELECT u.id FROM users u JOIN team_members tm ON tm.user_id=u.id
                     WHERE u.email=? AND tm.team_id=?""", (invited_email, tid)).fetchone():
        flash(f"{invited_email} est deja membre.", "error"); return redirect(back)
    if db.execute("""SELECT id FROM invitations
                     WHERE invited_email=? AND team_id=? AND status='pending'""",
                  (invited_email, tid)).fetchone():
        flash(f"Invitation deja en attente pour {invited_email}.", "error"); return redirect(back)

    code       = gen_invite_code()
    expires_at = (datetime.now() + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO invitations (code,team_id,leader_id,invited_email,expires_at) VALUES (?,?,?,?,?)",
               (code, tid, lid, invited_email, expires_at))
    db.commit()

    team     = db.execute("SELECT name,room_code FROM teams WHERE id=?", (tid,)).fetchone()
    join_url = url_for("onboarding", code=code, _external=True)
    ok, method = send_invitation_email(
        invited_email, session["name"], team["name"], code,
        team["room_code"], join_url, custom_message, invited_role)

    status = "Email envoye" if (ok and method == "sent") else "Simule (voir console)"
    flash(f"invitation_ok|{invited_email}|{code}|{team['room_code']}|{join_url}|{status}", "invite")
    return redirect(back)


# ════════════════════════════════════════════════════
#  WORKSPACE API - TASKS
# ════════════════════════════════════════════════════
@app.route("/api/tasks", methods=["GET"])
@login_required
def get_tasks():
    db  = get_db()
    tid = session.get("team_id")
    if not tid:
        return {"error": "No team"}, 400
    tasks = db.execute("""
        SELECT t.id, t.title, t.description, t.assigned_to, t.status,
               t.start_date, t.end_date, t.created_by,
               u_assigned.first_name, u_assigned.last_name,
               u_creator.first_name as creator_first, u_creator.last_name as creator_last,
               t.created_at
        FROM tasks t
        LEFT JOIN users u_assigned ON u_assigned.id = t.assigned_to
        LEFT JOIN users u_creator ON u_creator.id = t.created_by
        WHERE t.team_id=?
        ORDER BY t.created_at DESC
    """, (tid,)).fetchall()
    return {"tasks": [dict(t) for t in tasks]}

@app.route("/api/tasks", methods=["POST"])
@login_required
def create_task():
    db  = get_db()
    tid = session.get("team_id")
    uid = session.get("user_id")
    if not tid: return {"error": "No team"}, 400
    
    title       = request.json.get("title", "").strip()
    description = request.json.get("description", "").strip()
    assigned_to = request.json.get("assigned_to") or None
    start_date  = request.json.get("start_date") or None
    end_date    = request.json.get("end_date") or None
    status      = request.json.get("status", "to_do")
    
    if not title:
        return {"error": "Title required"}, 400
    
    cur = db.execute("""
        INSERT INTO tasks (team_id, title, description, assigned_to, start_date, end_date, status, created_by)
        VALUES (?,?,?,?,?,?,?,?)
    """, (tid, title, description, assigned_to, start_date, end_date, status, uid))
    db.commit()
    task_id = cur.lastrowid
    return {"task_id": task_id, "message": "Task created"}, 201

@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
@login_required
def update_task(task_id):
    db  = get_db()
    tid = session.get("team_id")
    if not tid: return {"error": "No team"}, 400
    
    task = db.execute("SELECT * FROM tasks WHERE id=? AND team_id=?", (task_id, tid)).fetchone()
    if not task:
        return {"error": "Task not found"}, 404
    
    title       = request.json.get("title", task["title"]).strip()
    description = request.json.get("description", task["description"] or "").strip()
    assigned_to = request.json.get("assigned_to") or None
    start_date  = request.json.get("start_date") or task["start_date"]
    end_date    = request.json.get("end_date") or task["end_date"]
    status      = request.json.get("status", task["status"])
    
    db.execute("""
        UPDATE tasks SET title=?, description=?, assigned_to=?, start_date=?, end_date=?, status=?
        WHERE id=?
    """, (title, description, assigned_to, start_date, end_date, status, task_id))
    db.commit()
    return {"message": "Task updated"}, 200

@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
@login_required
@leader_required
def delete_task(task_id):
    db  = get_db()
    tid = session.get("team_id")
    if not tid: return {"error": "No team"}, 400
    
    task = db.execute("SELECT * FROM tasks WHERE id=? AND team_id=?", (task_id, tid)).fetchone()
    if not task:
        return {"error": "Task not found"}, 404
    
    db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    db.commit()
    return {"message": "Task deleted"}, 200

# ════════════════════════════════════════════════════
#  WORKSPACE API - CHAT
# ════════════════════════════════════════════════════
@app.route("/api/chat", methods=["GET"])
@login_required
def get_chat_messages():
    db  = get_db()
    tid = session.get("team_id")
    if not tid: return {"error": "No team"}, 400
    
    messages = db.execute("""
        SELECT wc.id, wc.user_id, wc.message, wc.created_at,
               u.first_name, u.last_name
        FROM workspace_chat wc
        JOIN users u ON u.id = wc.user_id
        WHERE wc.team_id=?
        ORDER BY wc.created_at ASC
        LIMIT 100
    """, (tid,)).fetchall()
    return {"messages": [dict(m) for m in messages]}

@app.route("/api/chat", methods=["POST"])
@login_required
def send_chat_message():
    db  = get_db()
    tid = session.get("team_id")
    uid = session.get("user_id")
    if not tid: return {"error": "No team"}, 400
    
    message = request.json.get("message", "").strip()
    if not message:
        return {"error": "Message cannot be empty"}, 400
    
    db.execute("""
        INSERT INTO workspace_chat (team_id, user_id, message)
        VALUES (?,?,?)
    """, (tid, uid, message))
    db.commit()
    return {"message": "Message sent"}, 201

# ════════════════════════════════════════════════════
#  WORKSPACE API - MEMBERS
# ════════════════════════════════════════════════════
@app.route("/api/members/<int:user_id>", methods=["PUT"])
@login_required
@leader_required
def update_member(user_id):
    db  = get_db()
    tid = session.get("team_id")
    if not tid: return {"error": "No team"}, 400
    
    # Verify member is in team
    member = db.execute("""
        SELECT u.* FROM users u
        JOIN team_members tm ON tm.user_id = u.id
        WHERE u.id=? AND tm.team_id=?
    """, (user_id, tid)).fetchone()
    if not member:
        return {"error": "Member not found"}, 404
    
    first_name = request.json.get("first_name", member["first_name"]).strip()
    last_name  = request.json.get("last_name", member["last_name"]).strip()
    department = request.json.get("department", member["department"]).strip() if member["department"] else ""
    mission    = request.json.get("mission", member["mission"]).strip() if member["mission"] else ""
    phone      = request.json.get("phone", member["phone"]).strip() if member["phone"] else ""
    
    db.execute("""
        UPDATE users SET first_name=?, last_name=?, department=?, mission=?, phone=?
        WHERE id=?
    """, (first_name, last_name, department, mission, phone, user_id))
    db.commit()
    return {"message": "Member updated"}, 200

@app.route("/api/members/<int:user_id>", methods=["DELETE"])
@login_required
@leader_required
def delete_member(user_id):
    db  = get_db()
    tid = session.get("team_id")
    uid = session.get("user_id")
    if not tid: return {"error": "No team"}, 400
    
    # Prevent leader from deleting themselves
    if user_id == uid:
        return {"error": "Cannot delete yourself"}, 400
    
    # Verify member is in team
    member = db.execute("""
        SELECT * FROM team_members
        WHERE user_id=? AND team_id=?
    """, (user_id, tid)).fetchone()
    if not member:
        return {"error": "Member not found"}, 404
    
    # Delete member from team
    db.execute("DELETE FROM team_members WHERE user_id=? AND team_id=?", (user_id, tid))
    db.commit()
    return {"message": "Member removed"}, 200



@login_required
@leader_required
def invite():
    db             = get_db()
    tid            = session["team_id"]
    lid            = session["user_id"]
    invited_email  = request.form.get("invited_email",  "").strip().lower()
    invited_role   = request.form.get("invited_role",   "engineer").strip()
    custom_message = request.form.get("custom_message", "").strip()
    back           = request.referrer or url_for("dashboard")

    if not invited_email:
        flash("Email requis.", "error"); return redirect(back)
    if invited_email == session["email"]:
        flash("Vous ne pouvez pas vous inviter.", "error"); return redirect(back)
    if db.execute("""SELECT u.id FROM users u JOIN team_members tm ON tm.user_id=u.id
                     WHERE u.email=? AND tm.team_id=?""", (invited_email, tid)).fetchone():
        flash(f"{invited_email} est deja membre.", "error"); return redirect(back)
    if db.execute("""SELECT id FROM invitations
                     WHERE invited_email=? AND team_id=? AND status='pending'""",
                  (invited_email, tid)).fetchone():
        flash(f"Invitation deja en attente pour {invited_email}.", "error"); return redirect(back)

    code       = gen_invite_code()
    expires_at = (datetime.now() + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO invitations (code,team_id,leader_id,invited_email,expires_at) VALUES (?,?,?,?,?)",
               (code, tid, lid, invited_email, expires_at))
    db.commit()

    team     = db.execute("SELECT name,room_code FROM teams WHERE id=?", (tid,)).fetchone()
    join_url = url_for("onboarding", code=code, _external=True)
    ok, method = send_invitation_email(
        invited_email, session["name"], team["name"], code,
        team["room_code"], join_url, custom_message, invited_role)

    status = "Email envoye" if (ok and method == "sent") else "Simule (voir console)"
    flash(f"invitation_ok|{invited_email}|{code}|{team['room_code']}|{join_url}|{status}", "invite")
    return redirect(back)


# ════════════════════════════════════════════════════
#  ONBOARDING  (member joins via invite link)
# ════════════════════════════════════════════════════
@app.route("/onboarding")
def onboarding():
    code = request.args.get("code", "").strip().upper()
    db   = get_db()
    inv  = db.execute("SELECT * FROM invitations WHERE code=?", (code,)).fetchone()
    error, leader, team = None, None, None

    if not inv:
        error = "invalid"
    elif inv["status"] != "pending":
        error = inv["status"]
    elif datetime.now() > datetime.strptime(inv["expires_at"], "%Y-%m-%d %H:%M:%S"):
        db.execute("UPDATE invitations SET status='expired' WHERE code=?", (code,))
        db.commit()
        error = "expired"

    if not error and inv:
        leader = db.execute("SELECT first_name,last_name FROM users WHERE id=?",
                            (inv["leader_id"],)).fetchone()
        team   = db.execute("SELECT name,room_code FROM teams WHERE id=?",
                            (inv["team_id"],)).fetchone()

    return render_template("onboarding.html", code=code, inv=inv, error=error,
                           leader=leader, team=team, departments=DEPARTMENTS)


@app.route("/onboarding", methods=["POST"])
def onboarding_submit():
    db   = get_db()
    code = request.form.get("code",       "").strip().upper()
    fn   = request.form.get("first_name", "").strip()
    ln   = request.form.get("last_name",  "").strip()
    em   = request.form.get("email",      "").strip().lower()
    dept = request.form.get("department", "").strip()
    mis  = request.form.get("mission",    "").strip()
    ph   = request.form.get("phone",      "").strip()
    pwd  = request.form.get("password",   "").strip()

    inv = db.execute("SELECT * FROM invitations WHERE code=?", (code,)).fetchone()
    if not inv or inv["status"] != "pending":
        flash("Code invalide ou deja utilise.", "error")
        return redirect(url_for("onboarding", code=code))
    if datetime.now() > datetime.strptime(inv["expires_at"], "%Y-%m-%d %H:%M:%S"):
        db.execute("UPDATE invitations SET status='expired' WHERE code=?", (code,))
        db.commit()
        flash("Invitation expiree.", "error")
        return redirect(url_for("onboarding", code=code))
    if not all([fn, ln, em, dept, pwd]):
        flash("Champs obligatoires manquants.", "error")
        return redirect(url_for("onboarding", code=code))
    if len(pwd) < 6:
        flash("Mot de passe trop court (6 min).", "error")
        return redirect(url_for("onboarding", code=code))
    if db.execute("SELECT id FROM users WHERE email=?", (em,)).fetchone():
        flash("Email deja utilise. Connectez-vous directement.", "error")
        return redirect(url_for("login"))

    # Create engineer account
    cur = db.execute(
        """INSERT INTO users
           (first_name,last_name,email,password_hash,role,account_type,department,mission,phone)
           VALUES (?,?,?,?,'engineer','team',?,?,?)""",
        (fn, ln, em, generate_password_hash(pwd), dept, mis, ph))
    uid = cur.lastrowid

    db.execute("INSERT INTO team_members (team_id,user_id) VALUES (?,?)", (inv["team_id"], uid))
    db.execute("UPDATE invitations SET status='accepted' WHERE code=?", (code,))
    db.commit()

    # Auto-login → redirect directly to workspace
    session.update({"user_id": uid, "email": em,
                    "name": f"{fn} {ln}", "role": "engineer",
                    "team_id": inv["team_id"]})
    flash(f"Bienvenue dans l'equipe, {fn} ! Votre profil a ete enregistre.", "success")
    return redirect(url_for("dashboard"))


# ════════════════════════════════════════════════════
#  JOIN BY ROOM CODE  (already registered users)
# ════════════════════════════════════════════════════
@app.route("/join-room", methods=["GET", "POST"])
@login_required
def join_room():
    if request.method == "POST":
        room_code = request.form.get("room_code", "").strip().upper()
        db        = get_db()
        team      = db.execute("SELECT * FROM teams WHERE room_code=?", (room_code,)).fetchone()

        if not team:
            flash("Code Room invalide. Verifiez le code fourni par votre Leader.", "error")
            return render_template("join_room.html", room_code=room_code)

        uid = session["user_id"]
        if db.execute("SELECT id FROM team_members WHERE team_id=? AND user_id=?",
                      (team["id"], uid)).fetchone():
            flash("Vous etes deja membre de cette equipe.", "info")
            return redirect(url_for("dashboard"))

        db.execute("INSERT INTO team_members (team_id,user_id) VALUES (?,?)", (team["id"], uid))
        db.execute("UPDATE users SET role='engineer', account_type='team' WHERE id=?", (uid,))
        db.commit()
        session["team_id"] = team["id"]
        session["role"]    = "engineer"
        flash(f"Vous avez rejoint '{team['name']}' avec succes !", "success")
        return redirect(url_for("dashboard"))

    room_code = request.args.get("code", "")
    return render_template("join_room.html", room_code=room_code)


# ════════════════════════════════════════════════════
#  DASHBOARD INDEX
# ════════════════════════════════════════════════════
@app.route("/dashboard")
@login_required
def dashboard():
    db  = get_db()
    uid = session["user_id"]
    tid = session.get("team_id")

    # Tasks stats
    tasks = db.execute("SELECT * FROM tasks WHERE team_id=?", (tid,)).fetchall() if tid else []
    total    = len(tasks)
    done     = sum(1 for t in tasks if t["status"] == "done")
    progress = int((done / total * 100)) if total else 0

    # Reports stats
    pending_r  = db.execute("SELECT COUNT(*) FROM reports WHERE team_id=? AND status='pending'",  (tid,)).fetchone()[0] if tid else 0
    validated  = db.execute("SELECT COUNT(*) FROM reports WHERE team_id=? AND status='validated'",(tid,)).fetchone()[0] if tid else 0
    rejected   = db.execute("SELECT COUNT(*) FROM reports WHERE team_id=? AND status='rejected'", (tid,)).fetchone()[0] if tid else 0

    # Notifications (unread count)
    unread = db.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (uid,)).fetchone()[0]

    # Seed demo data if empty
    if tid and total == 0:
        demo_tasks = [
            ("Conception mecanique", "done",       "2024-04-01", "2024-04-10"),
            ("Simulation thermique", "in_progress", "2024-04-08", "2024-04-20"),
            ("Rapport final",        "pending",     "2024-04-18", "2024-04-30"),
            ("Revue de code",        "in_progress", "2024-04-12", "2024-04-22"),
            ("Tests unitaires",      "done",        "2024-04-05", "2024-04-14"),
        ]
        for title, status, sd, ed in demo_tasks:
            db.execute("INSERT INTO tasks (team_id,title,status,start_date,end_date) VALUES (?,?,?,?,?)",
                       (tid, title, status, sd, ed))
        db.commit()
        tasks = db.execute("SELECT * FROM tasks WHERE team_id=?", (tid,)).fetchall()
        total = len(tasks); done = sum(1 for t in tasks if t["status"] == "done")
        progress = int(done / total * 100)

    return render_template("dashboard/index.html",
                           tasks=tasks, total=total, done=done, progress=progress,
                           pending_r=pending_r, validated=validated, rejected=rejected,
                           unread=unread, role=session.get("role"))


# ════════════════════════════════════════════════════
#  CALCULATIONS & REPORTS
# ════════════════════════════════════════════════════
@app.route("/calculations")
@login_required
def calculations():
    db  = get_db()
    tid = session.get("team_id")
    uid = session["user_id"]
    reports = db.execute("""
        SELECT r.*, u.first_name, u.last_name FROM reports r
        JOIN users u ON u.id=r.author_id
        WHERE r.team_id=? ORDER BY r.created_at DESC
    """, (tid,)).fetchall() if tid else []
    unread = db.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (uid,)).fetchone()[0]
    return render_template("dashboard/calculations.html", reports=reports,
                           role=session.get("role"), unread=unread)

@app.route("/calculations/report/add", methods=["POST"])
@login_required
def add_report():
    db    = get_db()
    tid   = session["team_id"]
    uid   = session["user_id"]
    title = request.form.get("title","").strip()
    content = request.form.get("content","").strip()
    if title:
        db.execute("INSERT INTO reports (team_id,author_id,title,content) VALUES (?,?,?,?)",
                   (tid, uid, title, content))
        # Notify leader
        leader = db.execute("SELECT leader_id FROM teams WHERE id=?", (tid,)).fetchone()
        if leader:
            db.execute("INSERT INTO notifications (user_id,type,message,link) VALUES (?,?,?,?)",
                       (leader["leader_id"], "report",
                        f"Nouveau rapport soumis : {title}", "/calculations"))
        db.commit()
        flash("Rapport soumis.", "success")
    return redirect(url_for("calculations"))

@app.route("/calculations/report/<int:rid>/validate", methods=["POST"])
@login_required
def validate_report(rid):
    db     = get_db()
    action = request.form.get("action", "validated")
    rep    = db.execute("SELECT * FROM reports WHERE id=?", (rid,)).fetchone()
    if rep:
        db.execute("UPDATE reports SET status=? WHERE id=?", (action, rid))
        db.execute("INSERT INTO notifications (user_id,type,message,link) VALUES (?,?,?,?)",
                   (rep["author_id"], "report",
                    f"Votre rapport a ete {'valide' if action=='validated' else 'rejete'}.",
                    "/calculations"))
        db.commit()
        flash(f"Rapport {'valide' if action=='validated' else 'rejete'}.", "success")
    return redirect(url_for("calculations"))


# ════════════════════════════════════════════════════
#  COMMUNICATION & NOTES
# ════════════════════════════════════════════════════
@app.route("/communication")
@login_required
def communication():
    db  = get_db()
    uid = session["user_id"]
    tid = session.get("team_id")
    unread = db.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (uid,)).fetchone()[0]
    return render_template("dashboard/communication.html",
                           role=session.get("role"), unread=unread)


# ════════════════════════════════════════════════════
#  NOTIFICATIONS API
# ════════════════════════════════════════════════════
@app.route("/api/notifications")
@login_required
def api_notifications():
    from flask import jsonify
    db  = get_db()
    uid = session["user_id"]
    rows = db.execute("""SELECT id,type,message,link,is_read,created_at
                         FROM notifications WHERE user_id=?
                         ORDER BY created_at DESC LIMIT 20""", (uid,)).fetchall()
    notifs = [dict(r) for r in rows]
    unread = sum(1 for n in notifs if not n["is_read"])
    return jsonify({"notifications": notifs, "unread": unread})

@app.route("/api/notifications/read", methods=["POST"])
@login_required
def mark_notifications_read():
    from flask import jsonify
    get_db().execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (session["user_id"],))
    get_db().commit()
    return jsonify({"ok": True})


# ════════════════════════════════════════════════════
if __name__ == "__main__":
    init_db()
    app.run(debug=True, host="0.0.0.0", port=5000)

