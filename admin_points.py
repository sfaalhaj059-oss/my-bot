import time
import discord
from discord import app_commands

ROLE_KEY = "points_admin_role"
DEFAULT_GID = 1373071201047679037  # سيرفر تلي: ينسب له القديم


def setup_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS adjustments ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, "
        "points INTEGER, reason TEXT, by_id INTEGER, ts INTEGER, "
        "guild_id INTEGER)"
    )
    cols = [r[1] for r in db.execute("PRAGMA table_info(adjustments)").fetchall()]
    if "guild_id" not in cols:
        db.execute("ALTER TABLE adjustments ADD COLUMN guild_id INTEGER")
    db.execute(
        "UPDATE adjustments SET guild_id=? WHERE guild_id IS NULL",
        (DEFAULT_GID,),
    )
    old = db.execute("SELECT value FROM config WHERE key=?", (ROLE_KEY,)).fetchone()
    if old:
        db.execute(
            "INSERT OR IGNORE INTO config (key, value) VALUES (?, ?)",
            (f"{ROLE_KEY}:{DEFAULT_GID}", old[0]),
        )
        db.execute("DELETE FROM config WHERE key=?", (ROLE_KEY,))
    db.commit()


def role_id(db, gid):
    r = db.execute(
        "SELECT value FROM config WHERE key=?", (f"{ROLE_KEY}:{gid}",)
    ).fetchone()
    return int(r[0]) if r else 0


def adj_total(db, uid, since=0, gid=None):
    if gid is None:
        r = db.execute(
            "SELECT COALESCE(SUM(points),0) FROM adjustments "
            "WHERE user_id=? AND ts>=?",
            (uid, since),
        ).fetchone()
    else:
        r = db.execute(
            "SELECT COALESCE(SUM(points),0) FROM adjustments "
            "WHERE user_id=? AND ts>=? AND guild_id=?",
            (uid, since, gid),
        ).fetchone()
    return r[0]


def can_manage(db, member):
    if member.guild_permissions.administrator:
        return True
    rid = role_id(db, member.guild.id)
    return rid != 0 and any(r.id == rid for r in member.roles)


NO_PERM = "❌ ما عندك صلاحية نقاط الإدارة."


def register(tree, db):
    setup_tables(db)
    group = app_commands.Group(
        name="admin_points", description="نقاط الإدارة", guild_only=True
    )

    async def apply(interaction, member, delta, reason):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(NO_PERM, ephemeral=True)
        db.execute(
            "INSERT INTO adjustments (user_id, points, reason, by_id, ts, guild_id) "
            "VALUES (?,?,?,?,?,?)",
            (member.id, delta, reason, interaction.user.id,
             int(time.time()), interaction.guild_id),
        )
        db.commit()
        sign = "➕ إضافة" if delta > 0 else "➖ خصم"
        await interaction.response.send_message(
            f"{sign} {abs(delta)} نقطة لـ {member.mention}\n"
            f"السبب: {reason}\nبواسطة: {interaction.user.mention}"
        )

    @group.command(name="add", description="إضافة نقاط لعضو")
    @app_commands.describe(member="العضو", points="عدد النقاط", reason="السبب")
    async def add(interaction: discord.Interaction, member: discord.Member,
                  points: app_commands.Range[int, 1, 10000], reason: str = "بدون سبب"):
        await apply(interaction, member, points, reason)

    @group.command(name="remove", description="خصم نقاط من عضو")
    @app_commands.describe(member="العضو", points="عدد النقاط", reason="السبب")
    async def remove(interaction: discord.Interaction, member: discord.Member,
                     points: app_commands.Range[int, 1, 10000], reason: str = "بدون سبب"):
        await apply(interaction, member, -points, reason)

    @group.command(name="role", description="تحديد الرتبة المسؤولة عن الخصم والإضافة")
    @app_commands.describe(role="الرتبة")
    async def role(interaction: discord.Interaction, role: discord.Role):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ هذا الأمر للأدمن فقط.", ephemeral=True
            )
        db.execute(
            "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
            (f"{ROLE_KEY}:{interaction.guild_id}", str(role.id)),
        )
        db.commit()
        await interaction.response.send_message(
            f"✅ الرتبة المسؤولة عن نقاط الإدارة صارت {role.mention}"
        )

    @group.command(name="log", description="آخر تعديلات نقاط عضو")
    @app_commands.describe(member="العضو")
    async def log(interaction: discord.Interaction, member: discord.Member):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(NO_PERM, ephemeral=True)
        rows = db.execute(
            "SELECT points, reason, by_id, ts FROM adjustments "
            "WHERE user_id=? AND guild_id=? ORDER BY ts DESC LIMIT 10",
            (member.id, interaction.guild_id),
        ).fetchall()
        if not rows:
            return await interaction.response.send_message(
                "ما فيه تعديلات لهذا العضو.", ephemeral=True
            )
        lines = [
            f"{p:+d} | {r} | <@{b}> | <t:{t}:R>" for p, r, b, t in rows
        ]
        await interaction.response.send_message(
            f"📜 آخر تعديلات {member.mention}\n" + "\n".join(lines),
            ephemeral=True,
        )

    @group.command(name="top", description="ترتيب نقاط الإدارة")
    async def top(interaction: discord.Interaction):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(NO_PERM, ephemeral=True)
        rows = db.execute(
            "SELECT user_id, "
            "SUM(CASE WHEN points>0 THEN points ELSE 0 END), "
            "SUM(CASE WHEN points<0 THEN -points ELSE 0 END), "
            "SUM(points) FROM adjustments WHERE guild_id=? "
            "GROUP BY user_id ORDER BY SUM(points) DESC LIMIT 15",
            (interaction.guild_id,),
        ).fetchall()
        if not rows:
            return await interaction.response.send_message(
                "ما فيه نقاط إدارة بعد.", ephemeral=True
            )
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (uid, a, d, n) in enumerate(rows, 1):
            m = medals[i - 1] if i <= 3 else f"{i}."
            lines.append(f"{m} <@{uid}> ➕{a} ➖{d} = **{n:+d}**")
        embed = discord.Embed(
            title="🛡️ ترتيب نقاط الإدارة",
            description="\n".join(lines),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed)

    @group.command(name="mine", description="نقاط الإدارة عندك")
    async def mine(interaction: discord.Interaction):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(NO_PERM, ephemeral=True)
        total = adj_total(db, interaction.user.id, gid=interaction.guild_id)
        await interaction.response.send_message(
            f"نقاط الإدارة عندك: **{total}**", ephemeral=True
        )

    tree.add_command(group)
