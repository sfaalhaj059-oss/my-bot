import os, secrets, hashlib, html
from urllib.parse import urlencode
import requests
from flask import Blueprint, redirect, request, session

CLIENT_ID = "1578114638258770032"
REDIRECT = "http://127.0.0.1:5000/callback"
API = "https://discord.com/api"
bp = Blueprint("auth", __name__)

def bot_guilds():
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_KEY", "")
    r = requests.get(url + "/rest/v1/guilds?select=guild_id",
        headers={"apikey": key, "Authorization": "Bearer " + key}, timeout=15)
    return {str(x["guild_id"]) for x in r.json()} if r.status_code == 200 else set()

def init(app):
    sec = os.environ.get("DISCORD_CLIENT_SECRET", "")
    app.secret_key = hashlib.sha256(("sess" + sec).encode()).hexdigest()
    app.register_blueprint(bp)

@bp.route("/login")
def login():
    state = secrets.token_urlsafe(16)
    session["state"] = state
    q = urlencode({"client_id": CLIENT_ID, "redirect_uri": REDIRECT,
                   "response_type": "code", "scope": "identify guilds",
                   "state": state})
    return redirect(API + "/oauth2/authorize?" + q)

@bp.route("/callback")
def callback():
    if request.args.get("state") != session.pop("state", None):
        return "state error", 400
    code = request.args.get("code")
    if not code:
        return "no code", 400
    r = requests.post(API + "/oauth2/token", data={
        "client_id": CLIENT_ID,
        "client_secret": os.environ.get("DISCORD_CLIENT_SECRET", ""),
        "grant_type": "authorization_code",
        "code": code, "redirect_uri": REDIRECT}, timeout=15)
    if r.status_code != 200:
        return "token error", 400
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    me = requests.get(API + "/users/@me", headers=h, timeout=15).json()
    gs = requests.get(API + "/users/@me/guilds", headers=h, timeout=15).json()
    session["user"] = {"id": me["id"],
                       "name": me.get("global_name") or me["username"]}
    bg = bot_guilds()
    session["guilds"] = [{"id": g["id"], "name": g["name"]} for g in gs
        if g["id"] in bg and (g.get("owner") or (int(g.get("permissions", 0)) & 0x28))]
    return redirect("/me")

@bp.route("/me")
def me():
    u = session.get("user")
    if not u:
        return redirect("/login")
    items = "".join("<li>%s</li>" % html.escape(g["name"])
                    for g in session.get("guilds", []))
    return ("<meta charset=utf-8><body style='font-family:sans-serif;"
            "padding:20px'><h2>%s</h2><p>Servers you manage:</p><ul>%s</ul>"
            "<a href='/logout'>logout</a></body>"
            % (html.escape(u["name"]), items))

@bp.route("/logout")
def logout():
    session.clear()
    return redirect("/")
