# SPDX-License-Identifier: GPL-3.0-or-later
from django.contrib import admin
from .models import Family, ParentMembership, ChildAccount

admin.site.register(Family)
@admin.register(ParentMembership)
class ParentMembershipAdmin(admin.ModelAdmin):
    list_display = ("family", "user", "manage_members")
    list_filter = ("manage_members",)
    search_fields = ("family__name", "user__username")
admin.site.register(ChildAccount)
