from django.urls import path

from . import views

app_name = "workflows"

urlpatterns = [
    path(
        "",
        views.application_list,
        name="application_list",
    ),

    path(
        "applications/<int:application_id>/",
        views.application_detail,
        name="application_detail",
    ),

    path(
        "approvals/",
        views.approval_dashboard,
        name="approval_dashboard",
    ),

    path(
        "requests/<int:request_id>/",
        views.request_detail,
        name="request_detail",
    ),

    path(
        "requests/<int:request_id>/transition/<int:transition_id>/",
        views.execute_transition,
        name="execute_transition",
    ),

    path(
        "requests/<int:request_id>/resubmit/",
        views.resubmit_request,
        name="resubmit_request",
    ),

    path(
        "manage/applications/",
        views.manage_applications,
        name="manage_applications",
    ),

    path(
        "manage/applications/create/",
        views.create_application,
        name="create_application",
    ),

    path(
        "manage/applications/<int:application_id>/edit/",
        views.edit_application,
        name="edit_application",
    ),

    path(
        "manage/applications/<int:application_id>/toggle/",
        views.toggle_application,
        name="toggle_application",
    ),

    path(
        "manage/applications/<int:application_id>/eligibility/",
        views.manage_eligibility_rules,
        name="manage_eligibility_rules",
    ),

    path(
        "manage/applications/<int:application_id>/approval-policy/",
        views.configure_approval_policy,
        name="configure_approval_policy",
    ),

    path(
        "manage/applications/<int:application_id>/eligibility/<int:rule_id>/delete/",
        views.delete_eligibility_rule,
        name="delete_eligibility_rule",
    ),

    path(
       "manage/applications/<int:application_id>/eligibility/<int:rule_id>/edit/",
        views.edit_eligibility_rule,
        name="edit_eligibility_rule",
    ),
]