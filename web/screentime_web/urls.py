# SPDX-License-Identifier: GPL-3.0-or-later
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic import TemplateView
from portal import views, families, devices, device_pair, passkeys, app_guard
from portal.security import ParentLoginView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", ParentLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("families/", families.overview, name="families"),
    path("families/create/", families.create_family, name="create_family"),
    path("families/<int:pk>/rename/", families.rename_family, name="rename_family"),
    path("families/<int:pk>/children/create/", families.create_child, name="create_child"),
    path("children/<int:pk>/rename/", families.rename_child, name="rename_child"),
    path("children/<int:pk>/delete/", families.delete_child, name="delete_child"),
    path("children/<int:pk>/setup/", families.repair_child, name="repair_child"),
    path("settings/", views.preferences, name="preferences"),
    path("settings/security/", passkeys.settings_page, name="security"),
    path("settings/security/app-protection/", app_guard.configure, name="app_guard_configure"),
    path("unlock/", app_guard.unlock_page, name="app_unlock"),
    path("unlock/start/", app_guard.unlock_start, name="app_unlock_start"),
    path("unlock/finish/", app_guard.unlock_finish, name="app_unlock_finish"),
    path("unlock/lock/", app_guard.lock_now, name="app_lock"),
    path("unlock/status/", app_guard.status, name="app_guard_status"),
    path("settings/security/passkeys/start/", passkeys.register_start, name="passkey_register_start"),
    path("settings/security/passkeys/finish/", passkeys.register_finish, name="passkey_register_finish"),
    path("settings/security/passkeys/<int:pk>/remove/", passkeys.remove, name="passkey_remove"),
    path("settings/security/logout-all/", passkeys.logout_all, name="logout_all"),
    path("login/passkey/start/", passkeys.login_start, name="passkey_login_start"),
    path("login/passkey/finish/", passkeys.login_finish, name="passkey_login_finish"),
    path("help/", views.help_page, name="help"),
    path("service-worker.js", views.service_worker, name="service_worker"),
    path("history/", views.dashboard, {"section": "history"}, name="history"),
    path("children/<int:pk>/history/", views.child_history, name="child_history"),
    path("devices/", devices.overview, name="devices"),
    path("devices/family/<int:pk>/add/", devices.create, name="create_device"),
    path("devices/<int:pk>/delete/", devices.delete_device, name="delete_device"),
    path("devices/<int:pk>/access/", devices.add_access, name="add_device_access"),
    path("devices/access/<int:pk>/code/", devices.issue_code, name="issue_pair_code"),
    path("devices/access/<int:pk>/revoke/", devices.revoke_access, name="revoke_device_access"),
    path("pair/", device_pair.find, name="pair_find"),
    path("pair/<uuid:public_id>/", device_pair.approve, name="pair_approve"),
    path("api/v1/device-pair/start/", device_pair.start, name="device_pair_start"),
    path("api/v1/device-pair/poll/", device_pair.poll, name="device_pair_poll"),
    path("api/v1/pair/", devices.redeem, name="redeem_pair_code"),
    path("i18n/", include("django.conf.urls.i18n")),
    path("children/<int:pk>/state/", views.account_state, name="account_state"),
    path("children/<int:pk>/adjust/", views.adjust, name="adjust"),
    path("children/<int:pk>/reset/", views.confirm_reset, name="confirm_reset"),
    path("children/<int:pk>/credit/", views.credit, name="credit"),
    path("manifest.webmanifest", TemplateView.as_view(
        template_name="portal/manifest.webmanifest",
        content_type="application/manifest+json"), name="manifest"),
]
