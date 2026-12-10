import time
import discord
from discord import app_commands

ROLE_KEY = "points_admin_role"


def setup_tables(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS adjustments ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, "
        "points INTEGER, reason TEXT, by_id INTEGER, ts INTEGER)"
    )
    db.commit()


def role_id(db):
    r = db.execute("SELECT value FROM config WHERE key=?", (ROLE_KEY,)).fetchone()
    return int(r[0]) if r else 0


def adj_total(db, uid, since=0):
    r = db.execute(
        "SELECT COALESCE(SUM(points),0) FROM adjustments WHERE user_id=? AND ts>=?",
        (uid, since),
    ).fetchone()
    return r[0]


def can_manage(db, member):
    if member.guild_permissions.administrator:
        return True
    rid = role_id(db)
    return rid != 0 and any(r.id == rid for r in member.roles)


def register(tree, db):
    setup_tables(db)
    group = app_commands.Group(
        name="admin_points", description="نقاط الإدارة", guild_only=True
    )

    async def apply(interaction, member, delta, reason):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(
                "❌ ما عندك صلاحية نقاط الإدارة.", ephemeral=True
            )
        db.execute(
            "INSERT INTO adjustments (user_id, points, reason, by_id, ts) VALUES (?,?,?,?,?)",
            (member.id, delta, reason, interaction.user.id, int(time.time())),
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
            (ROLE_KEY, str(role.id)),
        )
        db.commit()
        await interaction.response.send_message(
            f"✅ الرتبة المسؤولة عن نقاط الإدارة صارت {role.mention}"
        )

    @group.command(name="log", description="آخر تعديلات نقاط عضو")
    @app_commands.describe(member="العضو")
    async def log(interaction: discord.Interaction, member: discord.Member):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(
                "❌ ما عندك صلاحية نقاط الإدارة.", ephemeral=True
            )
        rows = db.execute(
            "SELECT points, reason, by_id, ts FROM adjustments "
            "WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (member.id,),
        ).fetchall()
        if not rows:
            return await interaction.response.send_message(
                "ما فيه تعديلات لهذا العضو.", ephemeral=True
            )
        lines = [
            f"{'➕' if p > 0 else '➖'} {abs(p)} | {r} | <@{b}> | <t:{t}:R>"
            for p, r, b, t in rows
        ]
        total = adj_total(db, member.id)
        await interaction.response.send_message(
            f"**سجل {member.display_name}** (المجموع: {total:+d})\n" + "\n".join(lines),
            ephemeral=True,
        )

    @group.command(name="top", description="ترتيب الأعضاء حسب نقاط الإدارة")
    async def top(interaction: discord.Interaction):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(
                "❌ ما عندك صلاحية نقاط الإدارة.", ephemeral=True
            )
        rows = db.execute(
            "SELECT user_id, "
            "SUM(CASE WHEN points>0 THEN points ELSE 0 END), "
            "SUM(CASE WHEN points<0 THEN -points ELSE 0 END), "
            "SUM(points) FROM adjustments "
            "GROUP BY user_id ORDER BY SUM(points) DESC LIMIT 15"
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

    @group.command(name="mine", description="كم نقاط الإدارة عندك")
    async def mine(interaction: discord.Interaction):
        if not can_manage(db, interaction.user):
            return await interaction.response.send_message(
                "❌ هذا الأمر للإدارة فقط.", ephemeral=True
            )
        total = adj_total(db, interaction.user.id)
        await interaction.response.send_message(
            f"نقاط الإدارة عندك: **{total}**", ephemeral=True
        )

    tree.add_command(group)
