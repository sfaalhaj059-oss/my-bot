from perms import PermTree
import os
import time
import sqlite3
import datetime as dt

import discord
from discord import app_commands
from discord.ext import tasks

TOKEN = os.getenv("DISCORD_TOKEN", "")
ADMIN_ROLE_ID = int(os.getenv("ADMIN_ROLE_ID", "0"))
MINUTES_PER_POINT = int(os.getenv("MINUTES_PER_POINT", "10"))
MAX_SESSION_HOURS = int(os.getenv("MAX_SESSION_HOURS", "12"))
TZ_OFFSET = int(os.getenv("TZ_OFFSET", "2"))
DEFAULT_GID = 1373071201047679037

db = sqlite3.connect("attendance.db")
db.execute("CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, start INTEGER, end INTEGER, guild_id INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS names (user_id INTEGER PRIMARY KEY, name TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS guilds (guild_id INTEGER PRIMARY KEY, name TEXT, icon TEXT, members INTEGER)")
_cols = [r[1] for r in db.execute("PRAGMA table_info(sessions)").fetchall()]
if "guild_id" not in _cols:
    db.execute("ALTER TABLE sessions ADD COLUMN guild_id INTEGER")
db.execute("UPDATE sessions SET guild_id=? WHERE guild_id IS NULL", (DEFAULT_GID,))
for _k in ("channel_id", "message_id"):
    _r = db.execute("SELECT value FROM config WHERE key=?", (_k,)).fetchone()
    if _r:
        db.execute("INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)", (f"{_k}:{DEFAULT_GID}", _r[0]))
        db.execute("DELETE FROM config WHERE key=?", (_k,))
db.commit()


def get_cfg(key):
    row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_cfg(key, value):
    db.execute("INSERT OR REPLACE INTO config VALUES (?, ?)", (key, str(value)))
    db.commit()


def week_start_ts():
    tz = dt.timezone(dt.timedelta(hours=TZ_OFFSET))
    now = dt.datetime.now(tz)
    days_since_sat = (now.weekday() - 5) % 7
    start = (now - dt.timedelta(days=days_since_sat)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def total_seconds(user_id, gid, since=0):
    now = int(time.time())
    rows = db.execute(
        "SELECT start, end FROM sessions WHERE user_id=? AND guild_id=?",
        (user_id, gid),
    ).fetchall()
    total = 0
    for s, e in rows:
        e = e or now
        s = max(s, since)
        if e > s:
            total += e - s
    return total


def points_from_seconds(sec):
    return (sec // 60) // MINUTES_PER_POINT


def fmt_duration(sec):
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h}:{m:02d}"


def active_session(user_id, gid):
    return db.execute(
        "SELECT id, start FROM sessions WHERE user_id=? AND guild_id=? AND end IS NULL",
        (user_id, gid),
    ).fetchone()


def allowed(member):
    if member.guild.id != DEFAULT_GID or ADMIN_ROLE_ID == 0:
        return True
    return any(r.id == ADMIN_ROLE_ID for r in getattr(member, "roles", []))


def build_embed(gid):
    embed = discord.Embed(title="📋 سجل حضور الإدارة", color=discord.Color.blurple())

    on_duty = db.execute(
        "SELECT user_id, start FROM sessions WHERE guild_id=? AND end IS NULL ORDER BY start",
        (gid,),
    ).fetchall()
    if on_duty:
        lines = [f"🟢 <@{u}> — منذ <t:{s}:R>" for u, s in on_duty]
        embed.add_field(name="الآن موجودون", value="\n".join(lines)[:1024], inline=False)
    else:
        embed.add_field(name="الآن موجودون", value="لا أحد", inline=False)

    ws = week_start_ts()
    users = [r[0] for r in db.execute(
        "SELECT DISTINCT user_id FROM sessions WHERE guild_id=?", (gid,)).fetchall()]
    board = sorted(((u, total_seconds(u, gid, ws)) for u in users), key=lambda x: x[1], reverse=True)
    board = [b for b in board if b[1] > 0][:10]
    if board:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (u, sec) in enumerate(board):
            icon = medals[i] if i < 3 else f"`{i + 1}.`"
            lines.append(f"{icon} <@{u}> — {fmt_duration(sec)} — **{points_from_seconds(sec)}** نقطة")
        embed.add_field(name="🏆 ترتيب هذا الأسبوع", value="\n".join(lines)[:1024], inline=False)
    else:
        embed.add_field(name="🏆 ترتيب هذا الأسبوع", value="ما في بيانات بعد", inline=False)

    embed.set_footer(text=f"كل {MINUTES_PER_POINT} دقيقة = نقطة • يتحدث كل دقيقة")
    embed.timestamp = discord.utils.utcnow()
    return embed


class PanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="تسجيل دخول", style=discord.ButtonStyle.success, emoji="🟢", custom_id="att:in")
    async def check_in(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not allowed(interaction.user):
            return await interaction.response.send_message("❌ هذا الزر للإدارة فقط.", ephemeral=True)
        gid = interaction.guild_id
        if active_session(interaction.user.id, gid):
            return await interaction.response.send_message("أنت مسجل دخول أصلاً.", ephemeral=True)
        db.execute(
            "INSERT INTO sessions (user_id, start, end, guild_id) VALUES (?, ?, NULL, ?)",
            (interaction.user.id, int(time.time()), gid),
        )
        db.execute("INSERT OR REPLACE INTO names (user_id, name) VALUES (?, ?)",
                   (interaction.user.id, interaction.user.display_name))
        db.commit()
        await interaction.response.send_message("✅ تم تسجيل دخولك.", ephemeral=True)
        await update_panel(gid)

    @discord.ui.button(label="تسجيل خروج", style=discord.ButtonStyle.danger, emoji="🔴", custom_id="att:out")
    async def check_out(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not allowed(interaction.user):
            return await interaction.response.send_message("❌ هذا الزر للإدارة فقط.", ephemeral=True)
        gid = interaction.guild_id
        sess = active_session(interaction.user.id, gid)
        if not sess:
            return await interaction.response.send_message("ما عندك تسجيل دخول.", ephemeral=True)
        now = int(time.time())
        dur = now - sess[1]
        db.execute("UPDATE sessions SET end=? WHERE id=?", (now, sess[0]))
        db.commit()
        await interaction.response.send_message(
            f"✅ تم تسجيل خروجك. مدة الجلسة: {fmt_duration(dur)} (+{points_from_seconds(dur)} نقطة)",
            ephemeral=True,
        )
        await update_panel(gid)


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = PermTree(self)

    async def setup_hook(self):
        self.add_view(PanelView())
        import admin_points
        admin_points.register(self.tree, db)
        await self.tree.sync()
        refresh_loop.start()


bot = Bot()


def save_guilds():
    db.execute("DELETE FROM guilds")
    for g in bot.guilds:
        db.execute(
            "INSERT OR REPLACE INTO guilds (guild_id, name, icon, members) VALUES (?,?,?,?)",
            (g.id, g.name, g.icon.url if g.icon else "", g.member_count or 0),
        )
    db.commit()


@bot.event
async def on_ready():
    save_guilds()
    try:
        import perms
        for g in bot.guilds:
            perms.register_guild(g.id, g.name, g.icon.url if g.icon else "", g.member_count or 0)
    except Exception as e:
        print('guild_sync error', e)


@bot.event
async def on_guild_join(guild):
    save_guilds()
    try:
        import perms
        perms.register_guild(guild.id, guild.name, guild.icon.url if guild.icon else "", guild.member_count or 0)
    except Exception as e:
        print('guild_join error', e)


@bot.event
async def on_guild_remove(guild):
    save_guilds()
    try:
        import perms
        perms.client().table("guilds").delete().eq("guild_id", str(guild.id)).execute()
    except Exception as ex:
        print('guild_remove error', ex)



async def update_panel(gid):
    ch_id, msg_id = get_cfg(f"channel_id:{gid}"), get_cfg(f"message_id:{gid}")
    if not ch_id or not msg_id:
        return
    try:
        channel = bot.get_channel(int(ch_id)) or await bot.fetch_channel(int(ch_id))
        msg = await channel.fetch_message(int(msg_id))
        await msg.edit(embed=build_embed(gid), view=PanelView())
    except discord.NotFound:
        pass
    except discord.HTTPException:
        pass


@tasks.loop(minutes=1)
async def refresh_loop():
    limit = MAX_SESSION_HOURS * 3600
    now = int(time.time())
    for sid, start in db.execute("SELECT id, start FROM sessions WHERE end IS NULL").fetchall():
        if now - start > limit:
            db.execute("UPDATE sessions SET end=? WHERE id=?", (start + limit, sid))
    db.commit()
    for (k,) in db.execute("SELECT key FROM config WHERE key LIKE 'message_id:%'").fetchall():
        await update_panel(int(k.split(":")[1]))


@bot.tree.command(name="setup", description="إنشاء لوحة الحضور في هذه القناة")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def setup(interaction: discord.Interaction):
    await interaction.response.send_message("جاري الإنشاء...", ephemeral=True)
    gid = interaction.guild_id
    msg = await interaction.channel.send(embed=build_embed(gid), view=PanelView())
    set_cfg(f"channel_id:{gid}", interaction.channel.id)
    set_cfg(f"message_id:{gid}", msg.id)


@bot.tree.command(name="points", description="عرض نقاط عضو أو نقاطك")
@app_commands.describe(member="العضو (اختياري)")
@app_commands.guild_only()
async def points(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    gid = interaction.guild_id
    week = total_seconds(member.id, gid, week_start_ts())
    total = total_seconds(member.id, gid)
    embed = discord.Embed(title=f"📊 {member.display_name}", color=discord.Color.green())
    embed.add_field(name="هذا الأسبوع", value=f"{fmt_duration(week)} — **{points_from_seconds(week)}** نقطة")
    embed.add_field(name="الإجمالي", value=f"{fmt_duration(total)} — **{points_from_seconds(total)}** نقطة")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="resetweek", description="تصفير كل السجلات (للأدمن)")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def resetweek(interaction: discord.Interaction):
    gid = interaction.guild_id
    db.execute("DELETE FROM sessions WHERE guild_id=?", (gid,))
    db.commit()
    await interaction.response.send_message("تم تصفير كل السجلات.", ephemeral=True)
    await update_panel(gid)


bot.run(TOKEN)
