# SPDX-License-Identifier: GPL-3.0-or-later
from django.contrib import admin
from .models import Family, ParentMembership, ChildAccount

admin.site.register(Family)
admin.site.register(ParentMembership)
admin.site.register(ChildAccount)
