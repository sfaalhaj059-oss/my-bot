import os
from supabase import create_client

_c = None

def client():
    global _c
    if _c is None:
        _c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    return _c


def get_perm(guild_id, command):
    r = client().table("command_perms").select("enabled,allowed_roles").eq("guild_id", str(guild_id)).eq("command", command).execute()
    return r.data[0] if r.data else None


def register_guild(guild_id, name):
    client().table("guilds").upsert({"guild_id": str(guild_id), "name": name}).execute()


import discord
from discord import app_commands


class PermTree(app_commands.CommandTree):
    async def interaction_check(self, interaction):
        try:
            if not interaction.guild or interaction.user.guild_permissions.administrator:
                return True
            cmd = interaction.command.qualified_name if interaction.command else ""
            p = get_perm(interaction.guild.id, cmd)
            if p is None:
                return True
            if not p["enabled"]:
                await interaction.response.send_message("❌ هذا الأمر معطّل.", ephemeral=True)
                return False
            roles = p["allowed_roles"] or []
            if roles and not any(str(r.id) in roles for r in interaction.user.roles):
                await interaction.response.send_message("❌ ما عندك الرتبة المطلوبة.", ephemeral=True)
                return False
            return True
        except Exception:
            return True
