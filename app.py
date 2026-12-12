from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, session
import sqlite3
import os
import io
import secrets
import re
import threading
import time
from functools import wraps
from datetime import datetime, timedelta

import qrcode
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
DB_PATH = os.path.join(INSTANCE_DIR, "parking.db")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "smart-parking-college-demo-secret")

TOTAL_SLOTS = 20
RATE_PER_HOUR = 30
CURRENCY = "INR"
UPI_ID = "smartpark@upi"  # Demo UPI ID only. Replace with a real merchant UPI ID for real integration.

SLOT_LAYOUT = [
    ["P-01", "P-02", "P-03", "P-04", "P-05"],
    ["P-06", "P-07", "P-08", "P-09", "P-10"],
    ["P-11", "P-12", "P-13", "P-14", "P-15"],
    ["P-16", "P-17", "P-18", "P-19", "P-20"],
]


def db():
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    conn = db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            vehicle_number TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS slots (
            id INTEGER PRIMARY KEY,
            slot_number TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'vacant',
            sensor_mode INTEGER NOT NULL DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            email TEXT NOT NULL,
            vehicle_number TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            amount REAL NOT NULL,
            payment_status TEXT NOT NULL DEFAULT 'PENDING',
            payment_ref TEXT DEFAULT '',
            qr_token TEXT UNIQUE NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(slot_id) REFERENCES slots(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    # Safe migration for the original project database.
    user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "vehicle_number" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN vehicle_number TEXT DEFAULT ''")

    booking_cols = {r[1] for r in conn.execute("PRAGMA table_info(bookings)").fetchall()}
    for col, definition in [
        ("payment_ref", "TEXT DEFAULT ''"),
        ("user_id", "INTEGER"),
        ("checkin_status", "TEXT NOT NULL DEFAULT 'NOT_CHECKED_IN'"),
        ("checked_in_at", "TEXT DEFAULT ''"),
    ]:
        if col not in booking_cols:
            conn.execute(f"ALTER TABLE bookings ADD COLUMN {col} {definition}")

    admin_email = "admin@smartpark.local"
    if not conn.execute("SELECT id FROM users WHERE email=?", (admin_email,)).fetchone():
        conn.execute(
            """INSERT INTO users(name,email,password_hash,role,vehicle_number,created_at)
               VALUES(?,?,?,?,?,?)""",
            (
                "Administrator",
                admin_email,
                generate_password_hash("admin123"),
                "admin",
                "",
                datetime.now().isoformat(timespec="seconds"),
            ),
        )

    count = conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
    if count == 0:
        for i in range(1, TOTAL_SLOTS + 1):
            conn.execute(
                "INSERT INTO slots(id,slot_number,status,sensor_mode) VALUES(?,?,?,?)",
                (i, f"P-{i:02d}", "vacant", 0),
            )
    else:
        # Ensure all expected demo slots exist if a partial DB was supplied.
        for i in range(1, TOTAL_SLOTS + 1):
            conn.execute(
                "INSERT OR IGNORE INTO slots(id,slot_number,status,sensor_mode) VALUES(?,?,?,?)",
                (i, f"P-{i:02d}", "vacant", 0),
            )

    conn.commit()
    conn.close()


def refresh_slot_statuses():
    conn = db()
    now = datetime.now().isoformat(timespec="minutes")

    rows = conn.execute("SELECT id, sensor_mode FROM slots").fetchall()
    for row in rows:
        active = conn.execute(
            """
            SELECT 1 FROM bookings
            WHERE slot_id=?
              AND payment_status='PAID'
              AND datetime(start_time) <= datetime(?)
              AND datetime(end_time) > datetime(?)
            LIMIT 1
            """,
            (row["id"], now, now),
        ).fetchone()
        status = "occupied" if row["sensor_mode"] or active else "vacant"
        conn.execute("UPDATE slots SET status=? WHERE id=?", (status, row["id"]))

    conn.commit()
    conn.close()


def expire_unchecked_bookings():
    """Expire paid bookings that were not checked in within one hour of start."""
    conn = db()
    rows = conn.execute(
        """SELECT id, start_time FROM bookings
           WHERE payment_status='PAID' AND checkin_status='NOT_CHECKED_IN'"""
    ).fetchall()
    changed = False
    now = datetime.now()
    for row in rows:
        start = parse_datetime(row["start_time"])
        if start and now >= start + timedelta(hours=1):
            conn.execute(
                """UPDATE bookings SET payment_status='EXPIRED'
                   WHERE id=? AND payment_status='PAID'
                     AND checkin_status='NOT_CHECKED_IN'""",
                (row["id"],),
            )
            changed = True
    if changed:
        conn.commit()
    conn.close()
    if changed:
        refresh_slot_statuses()


def auto_expiry_worker():
    while True:
        try:
            expire_unchecked_bookings()
        except Exception:
            pass
        time.sleep(15)


def start_auto_expiry_worker():
    threading.Thread(target=auto_expiry_worker, name="smartpark-expiry", daemon=True).start()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please login first.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Admin login required.", "error")
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


def parse_datetime(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def validate_vehicle(value):
    value = re.sub(r"\s+", "", (value or "").upper())
    # Indian-style demo vehicle format. Allows common current formats.
    return value if re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}", value) else None


@app.route("/")
def home():
    expire_unchecked_bookings()
    refresh_slot_statuses()
    conn = db()
    slots = conn.execute("SELECT * FROM slots ORDER BY id").fetchall()
    total = len(slots)
    occupied = sum(1 for s in slots if s["status"] == "occupied")
    conn.close()
    return render_template(
        "index.html",
        slots=slots,
        total=total,
        occupied=occupied,
        vacant=total - occupied,
        rate=RATE_PER_HOUR,
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        vehicle = validate_vehicle(request.form.get("vehicle_number", ""))

        if not name or not email or not password or not vehicle:
            flash("Please enter valid details, including a vehicle number.", "error")
            return redirect(url_for("register"))
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return redirect(url_for("register"))
        if password != confirm:
            flash("Passwords do not match.", "error")
            return redirect(url_for("register"))

        conn = db()
        try:
            conn.execute(
                """INSERT INTO users(name,email,password_hash,role,vehicle_number,created_at)
                   VALUES(?,?,?,?,?,?)""",
                (
                    name,
                    email,
                    generate_password_hash(password),
                    "user",
                    vehicle,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            flash("An account with this email already exists.", "error")
            return redirect(url_for("register"))
        conn.close()
        flash("Registration successful. Please login.", "message")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = db()
        user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()

        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "error")
            return redirect(url_for("login"))

        session.clear()
        session.update(
            user_id=user["id"],
            name=user["name"],
            email=user["email"],
            role=user["role"],
            vehicle_number=user["vehicle_number"] or "",
        )
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out successfully.", "message")
    return redirect(url_for("home"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = db()
        user = conn.execute(
            "SELECT * FROM users WHERE email=? AND role='admin'", (email,)
        ).fetchone()
        conn.close()

        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid admin credentials.", "error")
            return redirect(url_for("admin_login"))

        session.clear()
        session.update(
            user_id=user["id"],
            name=user["name"],
            email=user["email"],
            role="admin",
            vehicle_number="",
        )
        return redirect(url_for("admin"))

    return render_template("admin_login.html")


@app.route("/dashboard")
@login_required
def dashboard():
    if session.get("role") == "admin":
        return redirect(url_for("admin"))

    expire_unchecked_bookings()
    refresh_slot_statuses()
    conn = db()
    slots = conn.execute("SELECT * FROM slots ORDER BY id").fetchall()
    bookings = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        WHERE b.user_id=?
        ORDER BY b.id DESC LIMIT 5
        """,
        (session["user_id"],),
    ).fetchall()

    total = len(slots)
    occupied = sum(1 for s in slots if s["status"] == "occupied")
    conn.close()

    return render_template(
        "dashboard.html",
        slots=slots,
        bookings=bookings,
        total=total,
        occupied=occupied,
        vacant=total - occupied,
        rate=RATE_PER_HOUR,
    )


@app.route("/api/slots")
def api_slots():
    expire_unchecked_bookings()
    refresh_slot_statuses()
    conn = db()
    slots = [dict(x) for x in conn.execute("SELECT * FROM slots ORDER BY id")]
    conn.close()
    return jsonify(slots)


@app.route("/book/<int:slot_id>", methods=["POST"])
@login_required
def book(slot_id):
    if session.get("role") != "user":
        flash("Only user accounts can make bookings.", "error")
        return redirect(url_for("admin"))

    vehicle = validate_vehicle(request.form.get("vehicle", ""))
    start = parse_datetime(request.form.get("start_time", ""))
    hours_raw = request.form.get("hours", "1")

    try:
        hours = float(hours_raw)
    except (TypeError, ValueError):
        hours = 0

    now = datetime.now().replace(second=0, microsecond=0)

    if not vehicle or not start:
        flash("Please enter a valid vehicle number and start time.", "error")
        return redirect(url_for("dashboard"))

    if start < now:
        flash("Start time cannot be in the past.", "error")
        return redirect(url_for("dashboard"))

    if hours <= 0 or hours > 24:
        flash("Duration must be between 1 and 24 hours.", "error")
        return redirect(url_for("dashboard"))

    # Keep demo duration options predictable.
    allowed_hours = {1, 2, 3, 4, 6, 8, 12, 24}
    if hours not in allowed_hours:
        flash("Please select one of the available durations.", "error")
        return redirect(url_for("dashboard"))

    end = start + timedelta(hours=hours)

    conn = db()
    slot = conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
    if not slot:
        conn.close()
        flash("Parking slot not found.", "error")
        return redirect(url_for("dashboard"))

    conflict = conn.execute(
        """
        SELECT 1 FROM bookings
        WHERE slot_id=?
          AND payment_status IN ('PENDING','PAID')
          AND datetime(start_time) < datetime(?)
          AND datetime(end_time) > datetime(?)
        LIMIT 1
        """,
        (slot_id, end.isoformat(timespec="minutes"), start.isoformat(timespec="minutes")),
    ).fetchone()

    if conflict or slot["sensor_mode"]:
        conn.close()
        flash("This slot is not available for the selected time.", "error")
        return redirect(url_for("dashboard"))

    amount = round(hours * RATE_PER_HOUR, 2)
    token = secrets.token_urlsafe(18)
    now_text = datetime.now().isoformat(timespec="seconds")

    cur = conn.execute(
        """
        INSERT INTO bookings
        (slot_id,user_id,customer_name,email,vehicle_number,start_time,end_time,
         amount,payment_status,payment_ref,qr_token,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            slot_id,
            session["user_id"],
            session["name"],
            session["email"],
            vehicle,
            start.isoformat(timespec="minutes"),
            end.isoformat(timespec="minutes"),
            amount,
            "PENDING",
            "",
            token,
            now_text,
        ),
    )
    booking_id = cur.lastrowid
    conn.commit()
    conn.close()

    return redirect(url_for("payment", booking_id=booking_id))


@app.route("/payment/<int:booking_id>", methods=["GET", "POST"])
@login_required
def payment(booking_id):
    conn = db()
    booking = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        WHERE b.id=? AND b.user_id=?
        """,
        (booking_id, session["user_id"]),
    ).fetchone()
    conn.close()

    if not booking:
        return "Booking not found", 404

    if request.method == "POST":
        if booking["payment_status"] == "PAID":
            return redirect(url_for("booking_success", booking_id=booking_id))

        payment_ref = request.form.get("payment_ref", "").strip()
        if not payment_ref:
            payment_ref = f"DEMO-{secrets.token_hex(5).upper()}"

        conn = db()
        conn.execute(
            "UPDATE bookings SET payment_status='PAID', payment_ref=? WHERE id=? AND user_id=?",
            (payment_ref, booking_id, session["user_id"]),
        )
        conn.commit()
        conn.close()

        flash("Demo payment successful. Your QR parking pass is ready.", "message")
        return redirect(url_for("booking_success", booking_id=booking_id))

    upi_payload = (
        f"upi://pay?pa={UPI_ID}&pn=SmartPark&am={booking['amount']:.2f}"
        f"&cu=INR&tn=Parking%20Booking%20{booking['id']}"
    )
    return render_template("payment.html", booking=booking, upi_payload=upi_payload, upi_id=UPI_ID)


@app.route("/booking/<int:booking_id>")
@login_required
def booking_success(booking_id):
    conn = db()
    booking = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        WHERE b.id=? AND (b.user_id=? OR ?='admin')
        """,
        (booking_id, session["user_id"], session.get("role")),
    ).fetchone()
    conn.close()

    if not booking:
        return "Booking not found", 404
    if booking["payment_status"] != "PAID":
        return redirect(url_for("payment", booking_id=booking_id))

    return render_template("booking_success.html", booking=booking)


@app.route("/booking/<int:booking_id>/qr")
@login_required
def booking_qr(booking_id):
    conn = db()
    booking = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        WHERE b.id=? AND (b.user_id=? OR ?='admin')
        """,
        (booking_id, session["user_id"], session.get("role")),
    ).fetchone()
    conn.close()

    if not booking:
        return "Booking not found", 404
    if booking["payment_status"] != "PAID":
        return "Payment required", 403

    payload = (
        f"SMART-PARKING|Booking:{booking['id']}|Slot:{booking['slot_number']}|"
        f"Vehicle:{booking['vehicle_number']}|From:{booking['start_time']}|"
        f"To:{booking['end_time']}|Amount:{booking['amount']:.2f}|"
        f"Payment:{booking['payment_ref']}|Token:{booking['qr_token']}"
    )
    img = qrcode.make(payload)
    output = io.BytesIO()
    img.save(output, format="PNG")
    output.seek(0)
    return send_file(
        output,
        mimetype="image/png",
        download_name=f"smartpark_ticket_{booking_id}.png",
    )


@app.route("/payment/<int:booking_id>/qr")
@login_required
def payment_qr(booking_id):
    conn = db()
    booking = conn.execute(
        "SELECT * FROM bookings WHERE id=? AND user_id=?",
        (booking_id, session["user_id"]),
    ).fetchone()
    conn.close()

    if not booking:
        return "Booking not found", 404
    if booking["payment_status"] == "PAID":
        return "Payment already completed.", 409

    upi_payload = (
        f"upi://pay?pa={UPI_ID}&pn=SmartPark&am={booking['amount']:.2f}"
        f"&cu=INR&tn=Parking%20Booking%20{booking['id']}"
    )
    img = qrcode.make(upi_payload)
    output = io.BytesIO()
    img.save(output, format="PNG")
    output.seek(0)
    return send_file(
        output,
        mimetype="image/png",
        download_name=f"smartpark_payment_{booking_id}.png",
    )


@app.route("/checkin/<int:booking_id>", methods=["POST"])
@login_required
def checkin(booking_id):
    if session.get("role") != "user":
        flash("Only user accounts can check in.", "error")
        return redirect(url_for("admin"))

    expire_unchecked_bookings()
    conn = db()
    booking = conn.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (booking_id, session["user_id"])).fetchone()
    if not booking:
        conn.close(); flash("Booking not found.", "error"); return redirect(url_for("my_bookings"))
    if booking["payment_status"] != "PAID":
        conn.close(); flash("Only a paid booking can be checked in.", "error"); return redirect(url_for("my_bookings"))
    if booking["checkin_status"] == "CHECKED_IN":
        conn.close(); flash("Vehicle is already checked in.", "message"); return redirect(url_for("booking_success", booking_id=booking_id))
    now = datetime.now()
    start = parse_datetime(booking["start_time"])
    end = parse_datetime(booking["end_time"])
    if not start or not end:
        conn.close(); flash("Invalid booking time.", "error"); return redirect(url_for("my_bookings"))
    if now < start:
        conn.close(); flash("Check-in opens when your booking starts.", "error"); return redirect(url_for("booking_success", booking_id=booking_id))
    if now >= end:
        conn.close(); flash("This booking has already ended.", "error"); return redirect(url_for("my_bookings"))
    conn.execute("UPDATE bookings SET checkin_status='CHECKED_IN', checked_in_at=? WHERE id=? AND user_id=? AND payment_status='PAID'", (now.isoformat(timespec="seconds"), booking_id, session["user_id"]))
    conn.commit(); conn.close()
    flash("Vehicle checked in successfully. The 1-hour no-show rule is cleared.", "message")
    return redirect(url_for("booking_success", booking_id=booking_id))


@app.route("/my-bookings")
@login_required
def my_bookings():
    if session.get("role") != "user":
        return redirect(url_for("admin"))

    conn = db()
    bookings = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        WHERE b.user_id=?
        ORDER BY b.id DESC
        """,
        (session["user_id"],),
    ).fetchall()
    conn.close()
    return render_template("my_bookings.html", bookings=bookings)


@app.route("/cancel/<int:booking_id>", methods=["POST"])
@login_required
def cancel_booking(booking_id):
    conn = db()
    booking = conn.execute(
        "SELECT * FROM bookings WHERE id=? AND user_id=?",
        (booking_id, session["user_id"]),
    ).fetchone()

    if not booking:
        conn.close()
        flash("Booking not found.", "error")
        return redirect(url_for("my_bookings"))

    if booking["payment_status"] == "CANCELLED":
        conn.close()
        flash("Booking is already cancelled.", "error")
        return redirect(url_for("my_bookings"))

    start = parse_datetime(booking["start_time"])
    if start and start <= datetime.now():
        conn.close()
        flash("A booking that has already started cannot be cancelled.", "error")
        return redirect(url_for("my_bookings"))

    conn.execute(
        "UPDATE bookings SET payment_status='CANCELLED' WHERE id=?",
        (booking_id,),
    )
    conn.commit()
    conn.close()
    flash("Booking cancelled.", "message")
    return redirect(url_for("my_bookings"))


@app.route("/admin")
@admin_required
def admin():
    expire_unchecked_bookings()
    refresh_slot_statuses()
    conn = db()
    slots = conn.execute("SELECT * FROM slots ORDER BY id").fetchall()
    bookings = conn.execute(
        """
        SELECT b.*, s.slot_number
        FROM bookings b JOIN slots s ON s.id=b.slot_id
        ORDER BY b.id DESC LIMIT 50
        """
    ).fetchall()

    total = conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
    occupied = conn.execute(
        "SELECT COUNT(*) FROM slots WHERE status='occupied'"
    ).fetchone()[0]
    revenue = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM bookings WHERE payment_status='PAID'"
    ).fetchone()[0]
    users = conn.execute(
        "SELECT COUNT(*) FROM users WHERE role='user'"
    ).fetchone()[0]
    conn.close()

    return render_template(
        "admin.html",
        slots=slots,
        bookings=bookings,
        total=total,
        occupied=occupied,
        revenue=revenue,
        users=users,
    )


@app.route("/admin/toggle/<int:slot_id>", methods=["POST"])
@admin_required
def toggle_sensor(slot_id):
    conn = db()
    row = conn.execute("SELECT sensor_mode FROM slots WHERE id=?", (slot_id,)).fetchone()
    if row:
        conn.execute(
            "UPDATE slots SET sensor_mode=? WHERE id=?",
            (0 if row["sensor_mode"] else 1, slot_id),
        )
        conn.commit()
    conn.close()
    return redirect(url_for("admin"))


@app.context_processor
def inject_context():
    return {
        "current_time": datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "logged_in": "user_id" in session,
        "user_name": session.get("name"),
        "user_role": session.get("role"),
        "user_vehicle": session.get("vehicle_number"),
    }


init_db()

if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
    start_auto_expiry_worker()

if __name__ == "__main__":
    app.run(debug=True)
