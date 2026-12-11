import os, time, sqlite3
import datetime as dt
from flask import Flask

DB = os.path.expanduser("~/attendance.db")
MINUTES_PER_POINT = 10
TZ_OFFSET = 2

app = Flask(__name__)
import auth; auth.init(app)

STYLE = "font-family:sans-serif;text-align:center;padding:30px"


def week_start_ts():
    tz = dt.timezone(dt.timedelta(hours=TZ_OFFSET))
    now = dt.datetime.now(tz)
    days_since_sat = (now.weekday() - 5) % 7
    start = (now - dt.timedelta(days=days_since_sat)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def points(sec):
    return (sec // 60) // MINUTES_PER_POINT


def name_of(uid):
    r = sqlite3.connect(DB).execute("SELECT name FROM names WHERE user_id=?", (uid,)).fetchone()
    return r[0] if r else uid


def fmt(sec):
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h}:{m:02d}"


def get_board():
    now = int(time.time())
    week = week_start_ts()
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT user_id, start, end FROM sessions").fetchall()
    con.close()
    data = {}
    for uid, s, e in rows:
        e = e or now
        d = data.setdefault(uid, [0, 0])
        if e > s:
            d[1] += e - s
        s2 = max(s, week)
        if e > s2:
            d[0] += e - s2
    board = [(uid, w, t) for uid, (w, t) in data.items()]
    board.sort(key=lambda x: x[1], reverse=True)
    return board


@app.route("/home.css")
def home_css():
    return open(os.path.expanduser("~/home.css")).read(), 200, {"Content-Type": "text/css; charset=utf-8"}


@app.route("/")
def home():
    return open(os.path.expanduser("~/home.html"), encoding="utf-8").read()


@app.route("/top")
def top():
    rows = ""
    for i, (uid, w, t) in enumerate(get_board(), 1):
        rows += (f"<tr><td>{['🥇','🥈','🥉'][i-1] if i<=3 else i}</td><td>{name_of(uid)}</td>"
                 f"<td dir=\"ltr\">{fmt(w)}</td><td><b>{points(w)}</b></td>"
                 f"<td dir=\"ltr\">{fmt(t)}</td><td><b>{points(t)}</b></td></tr>")
    if not rows:
        rows = '<tr><td colspan="6">ما فيه بيانات للحين</td></tr>'
    return f"""
    <html dir="rtl">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>الترتيب</title>
        <style>
  @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;600;700&display=swap');
  body {{ margin:0; padding:20px 14px; background:#0d0f17; color:#e8e9f0; font-family:'IBM Plex Sans Arabic',Tahoma,sans-serif; direction:rtl; }}
  h1 {{ font-size:26px; text-align:center; margin:12px 0 24px; }}
  .card {{ background:#1a1d29; border:1px solid #2a2e40; border-radius:20px; overflow:hidden; }}
  table {{ table-layout:fixed; width:100%; word-break:break-all; border-collapse:collapse; font-size:12px; }}
  th {{ color:#8b90a7; font-weight:600; padding:14px 8px; text-align:center; }}
  td {{ padding:14px 8px; text-align:center; border-top:1px solid #2a2e40; }}
  td b {{ color:#7b86ff; }}
  p {{ text-align:center; margin-top:24px; }}
  p a {{ display:inline-block; padding:12px 28px; border:1px solid #2a2e40; border-radius:14px; color:#e8e9f0; text-decoration:none; }}
</style>
    </head>
    <body>
        <h1>🏆 ترتيب الأسبوع</h1>
        <div class="card"><table>
            <tr><th>#</th><th>العضو</th><th>هذا الأسبوع</th><th>نقاط الأسبوع</th><th>الإجمالي</th><th>النقاط</th></tr>
            {rows}
        </table></div>
        <p><a href="/">الرئيسية</a></p>
    </body>
    </html>
    """



@app.route("/servers")
def servers():
    import html
    con = sqlite3.connect(DB)
    try:
        rows = con.execute("SELECT name, icon, members FROM guilds ORDER BY members DESC").fetchall()
    except sqlite3.OperationalError:
        rows = []
    con.close()
    cards = ""
    for n, i, m in rows:
        img = f'<img src="{html.escape(i)}" width="64" height="64" style="border-radius:50%">' if i else "🤖"
        cards += f'<div style="background:#1a1d29;border-radius:16px;padding:16px;margin:10px auto;max-width:360px">{img}<h3>{html.escape(n)}</h3><p>👥 {m}</p></div>'
    if not cards:
        cards = "<p>لا توجد سيرفرات بعد</p>"
    return f"""<html dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>السيرفرات</title></head>
<body style="margin:0;padding:20px;background:#0d0f17;color:#e8e9f0;font-family:sans-serif;text-align:center">
<h1>🌐 السيرفرات</h1>{cards}<p><a href="/" style="color:#7b86ff">الرئيسية</a></p></body></html>"""



@app.after_request
def dash_button(resp):
    from flask import request
    if request.path == "/" and resp.mimetype == "text/html":
        btn = '<a href="/login" style="position:fixed;bottom:18px;left:18px;background:#5b63f0;color:#fff;padding:12px 18px;border-radius:14px;text-decoration:none;font-weight:700;z-index:99">⚙️ لوحة التحكم</a>'
        data = resp.get_data(as_text=True)
        if "</body>" in data:
            resp.set_data(data.replace("</body>", btn + "</body>", 1))
    return resp


app.run(host="0.0.0.0", port=5000)
