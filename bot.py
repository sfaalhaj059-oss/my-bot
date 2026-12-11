from perms import PermTree
import os
import time
import sqlite3
import datetime as dt

import discord
from discord import app_commands
from discord.ext import tasks

# ====== الإعدادات (تتغير من متغيرات البيئة أو عدلها هنا) ======
TOKEN = os.getenv("DISCORD_TOKEN", "")
ADMIN_ROLE_ID = int(os.getenv("ADMIN_ROLE_ID", "0"))      # رتبة الإدارة المسموح لها (0 = الكل)
MINUTES_PER_POINT = int(os.getenv("MINUTES_PER_POINT", "10"))  # كل كم دقيقة = نقطة
MAX_SESSION_HOURS = int(os.getenv("MAX_SESSION_HOURS", "12"))  # إغلاق تلقائي لو نسي يسجل خروج
TZ_OFFSET = int(os.getenv("TZ_OFFSET", "2"))              # فرق التوقيت عن UTC (السودان = 2)
# ==============================================================

db = sqlite3.connect("attendance.db")
db.execute("CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, start INTEGER, end INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS names (user_id INTEGER PRIMARY KEY, name TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS guilds (guild_id INTEGER PRIMARY KEY, name TEXT, icon TEXT, members INTEGER)")
db.commit()


def get_cfg(key):
    row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_cfg(key, value):
    db.execute("INSERT OR REPLACE INTO config VALUES (?, ?)", (key, str(value)))
    db.commit()


def week_start_ts():
    """بداية الأسبوع: السبت 00:00 بتوقيتك."""
    tz = dt.timezone(dt.timedelta(hours=TZ_OFFSET))
    now = dt.datetime.now(tz)
    days_since_sat = (now.weekday() - 5) % 7  # Monday=0 ... Saturday=5
    start = (now - dt.timedelta(days=days_since_sat)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def total_seconds(user_id, since=0):
    now = int(time.time())
    rows = db.execute("SELECT start, end FROM sessions WHERE user_id=?", (user_id,)).fetchall()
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


def active_session(user_id):
    return db.execute("SELECT id, start FROM sessions WHERE user_id=? AND end IS NULL", (user_id,)).fetchone()


def allowed(member):
    if ADMIN_ROLE_ID == 0:
        return True
    return any(r.id == ADMIN_ROLE_ID for r in getattr(member, "roles", []))


def build_embed():
    now = int(time.time())
    embed = discord.Embed(title="📋 سجل حضور الإدارة", color=discord.Color.blurple())

    on_duty = db.execute("SELECT user_id, start FROM sessions WHERE end IS NULL ORDER BY start").fetchall()
    if on_duty:
        lines = [f"🟢 <@{u}> — دخل <t:{s}:R>" for u, s in on_duty]
        embed.add_field(name=f"المتواجدون الآن ({len(on_duty)})", value="\n".join(lines)[:1024], inline=False)
    else:
        embed.add_field(name="المتواجدون الآن", value="لا أحد", inline=False)

    ws = week_start_ts()
    users = [r[0] for r in db.execute("SELECT DISTINCT user_id FROM sessions").fetchall()]
    board = sorted(((u, total_seconds(u, ws)) for u in users), key=lambda x: x[1], reverse=True)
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
            return await interaction.response.send_message("هذا الزر للإدارة فقط.", ephemeral=True)
        if active_session(interaction.user.id):
            return await interaction.response.send_message("أنت مسجل دخول أصلاً.", ephemeral=True)
        db.execute("INSERT INTO sessions (user_id, start, end) VALUES (?, ?, NULL)", (interaction.user.id, int(time.time())))
        db.execute("INSERT OR REPLACE INTO names (user_id, name) VALUES (?, ?)", (interaction.user.id, interaction.user.display_name))
        db.commit()
        await interaction.response.send_message("✅ تم تسجيل دخولك.", ephemeral=True)
        await update_panel()

    @discord.ui.button(label="تسجيل خروج", style=discord.ButtonStyle.danger, emoji="🔴", custom_id="att:out")
    async def check_out(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not allowed(interaction.user):
            return await interaction.response.send_message("هذا الزر للإدارة فقط.", ephemeral=True)
        sess = active_session(interaction.user.id)
        if not sess:
            return await interaction.response.send_message("ما عندك تسجيل دخول.", ephemeral=True)
        now = int(time.time())
        db.execute("UPDATE sessions SET end=? WHERE id=?", (now, sess[0]))
        db.commit()
        dur = now - sess[1]
        await interaction.response.send_message(
            f"✅ تم تسجيل خروجك. مدة الجلسة: {fmt_duration(dur)} (+{points_from_seconds(dur)} نقطة)", ephemeral=True
        )
        await update_panel()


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
            perms.register_guild(g.id, g.name)
    except Exception as e:
        print('guild_sync error', e)


@bot.event
async def on_guild_join(guild):
    save_guilds()
    try:
        import perms
        perms.register_guild(guild.id, guild.name)
    except Exception as e:
        print('guild_join error', e)


@bot.event
async def on_guild_remove(guild):
    save_guilds()



async def update_panel():
    ch_id, msg_id = get_cfg("channel_id"), get_cfg("message_id")
    if not ch_id or not msg_id:
        return
    try:
        channel = bot.get_channel(int(ch_id)) or await bot.fetch_channel(int(ch_id))
        msg = await channel.fetch_message(int(msg_id))
        await msg.edit(embed=build_embed(), view=PanelView())
    except discord.NotFound:
        pass
    except discord.HTTPException:
        pass


@tasks.loop(minutes=1)
async def refresh_loop():
    # إغلاق الجلسات اللي نسوا فيها يسجلون خروج
    limit = MAX_SESSION_HOURS * 3600
    now = int(time.time())
    for sid, start in db.execute("SELECT id, start FROM sessions WHERE end IS NULL").fetchall():
        if now - start > limit:
            db.execute("UPDATE sessions SET end=? WHERE id=?", (start + limit, sid))
    db.commit()
    await update_panel()


@bot.tree.command(name="setup", description="إنشاء لوحة الحضور في هذه القناة")
@app_commands.default_permissions(administrator=True)
async def setup(interaction: discord.Interaction):
    await interaction.response.send_message("جاري إنشاء اللوحة...", ephemeral=True)
    msg = await interaction.channel.send(embed=build_embed(), view=PanelView())
    set_cfg("channel_id", interaction.channel.id)
    set_cfg("message_id", msg.id)


@bot.tree.command(name="points", description="عرض نقاطك أو نقاط عضو")
@app_commands.describe(member="العضو (اختياري)")
async def points(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    week = total_seconds(member.id, week_start_ts())
    total = total_seconds(member.id)
    embed = discord.Embed(title=f"📊 {member.display_name}", color=discord.Color.green())
    embed.add_field(name="هذا الأسبوع", value=f"{fmt_duration(week)} — **{points_from_seconds(week)}** نقطة")
    embed.add_field(name="الإجمالي", value=f"{fmt_duration(total)} — **{points_from_seconds(total)}** نقطة")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="resetweek", description="تصفير كل السجلات (للأدمن)")
@app_commands.default_permissions(administrator=True)
async def resetweek(interaction: discord.Interaction):
    db.execute("DELETE FROM sessions")
    db.commit()
    await interaction.response.send_message("تم تصفير كل السجلات.", ephemeral=True)
    await update_panel()


bot.run(TOKEN)
              
