# SPDX-License-Identifier: GPL-3.0-or-later
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import TemplateView
from portal import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("settings/", views.preferences, name="preferences"),
    path("history/", views.dashboard, {"section": "history"}, name="history"),
    path("devices/", views.dashboard, {"section": "devices"}, name="devices"),
    path("i18n/", include("django.conf.urls.i18n")),
    path("children/<int:pk>/adjust/", views.adjust, name="adjust"),
    path("children/<int:pk>/reset/", views.confirm_reset, name="confirm_reset"),
    path("children/<int:pk>/credit/", views.credit, name="credit"),
    path("manifest.webmanifest", TemplateView.as_view(
        template_name="portal/manifest.webmanifest",
        content_type="application/manifest+json"), name="manifest"),
]
