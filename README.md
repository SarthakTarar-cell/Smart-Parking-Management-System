# SmartPark Complete College Project

A polished Flask + SQLite smart parking management project.

## Included modules

1. Attractive public home page
2. User registration
3. User login/logout
4. User dashboard
5. Live parking map with vacant/occupied slots
6. Time-based booking
7. Automatic amount calculation
8. Demo UPI payment QR generation
9. Demo payment confirmation
10. Digital parking-ticket QR generation
11. My Bookings page
12. Admin login
13. Admin dashboard
14. Sensor ON/OFF simulation
15. Live slot refresh every 5 seconds
16. Booking conflict prevention
17. Password hashing
18. User-specific booking history

## Run on Windows

Open Command Prompt/PowerShell inside the `SmartParkingSystem` folder:

```text
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open:

```text
http://127.0.0.1:5000
```

## Demo admin account

```text
Email: admin@smartpark.local
Password: admin123
```

Change this before any real deployment.

## Important payment note

The payment QR is a UPI-style demo QR and the "I've Paid (Demo)" button marks the booking as paid locally. It does **not** verify or transfer real money.

For a real project deployment, use a legitimate payment provider such as Razorpay/UPI and verify the payment on the server using the provider's webhook/signature mechanism. Never trust a client-side "paid" button.

## Hardware / IoT upgrade path

The admin sensor switch currently simulates a physical parking sensor. For a hardware version:

- ESP32 controller
- IR or ultrasonic sensor per slot
- Wi-Fi connection
- Flask API endpoint for sensor updates
- SQLite/MySQL database
- Dashboard live polling/WebSocket
- Optional barrier gate and entry QR scanner

The existing `sensor_mode` database field is ready for this direction.

## Reset the demo database

Stop Flask and delete:

```text
instance/parking.db
```

Then run:

```text
python app.py
```

The database and 20 slots will be recreated automatically.


## 1-hour no-show auto-expiry

After a paid booking starts, the user has a 1-hour grace period to check in. If no check-in is recorded, the booking becomes `EXPIRED` and the slot is released. A lightweight background worker checks every 15 seconds, and the dashboard/API also runs the expiry check.

The project includes a **Check In Vehicle** button for a software-only college demo. In a hardware version, this can be triggered by an ESP32/IR/ultrasonic sensor or entrance QR scanner.

For a quick demo, temporarily change `timedelta(hours=1)` in `expire_unchecked_bookings()` to `timedelta(minutes=1)`, then restore it to 1 hour afterward.
